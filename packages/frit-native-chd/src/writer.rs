// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

use std::io::{self, BufWriter, Seek, SeekFrom, Write};
use std::sync::{Arc, Mutex};

use arrayvec::ArrayVec;
use chd::header::CodecType;
use chd::write::{ChdWriteOptions, ChdWriter};
use pyo3::exceptions::{PyOSError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use rayon::prelude::*;

use crate::chd_error;

fn codec_type(tag: &str) -> PyResult<CodecType> {
    Ok(match tag {
        "zlib" => CodecType::ZLibV5,
        "zstd" => CodecType::ZstdV5,
        "lzma" => CodecType::LzmaV5,
        "huff" => CodecType::HuffV5,
        "flac" => CodecType::FlacV5,
        "cdzl" => CodecType::ZLibCdV5,
        "cdzs" => CodecType::ZstdCdV5,
        "cdlz" => CodecType::LzmaCdV5,
        "cdfl" => CodecType::FlacCdV5,
        "avhu" => CodecType::AVHuffV5,
        _ => return Err(PyValueError::new_err(format!("unknown CHD codec {tag}"))),
    })
}

type Metadata = Vec<(u32, Vec<u8>, bool)>;

// Python calls are batched through a buffer of this size.
const OUTPUT_BUFFER: usize = 1 << 20;

/// The first Python exception raised by a stream, kept so that it reaches the
/// caller instead of the I/O error the CHD writer reports for it.
type ErrorSlot = Arc<Mutex<Option<PyErr>>>;

fn keep(slot: &ErrorSlot, error: PyErr) -> io::Error {
    let message = error.to_string();
    if let Ok(mut kept) = slot.lock() {
        kept.get_or_insert(error);
    }
    io::Error::other(message)
}

fn take(slot: &ErrorSlot) -> Option<PyErr> {
    slot.lock().ok().and_then(|mut kept| kept.take())
}

/// A seekable Python binary stream opened for writing.
struct PyWriter {
    stream: Py<PyAny>,
    error: ErrorSlot,
}

impl Write for PyWriter {
    fn write(&mut self, buffer: &[u8]) -> io::Result<usize> {
        Python::attach(|py| {
            let written = self
                .stream
                .call_method1(py, "write", (PyBytes::new(py, buffer),))?;
            match written.extract::<Option<usize>>(py)? {
                Some(count) if count <= buffer.len() => Ok(count),
                _ => Err(PyValueError::new_err(
                    "CHD output stream did not accept the data written to it",
                )),
            }
        })
        .map_err(|error| keep(&self.error, error))
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

impl Seek for PyWriter {
    fn seek(&mut self, from: SeekFrom) -> io::Result<u64> {
        let (offset, whence) = match from {
            SeekFrom::Start(offset) => (i128::from(offset), 0),
            SeekFrom::Current(offset) => (i128::from(offset), 1),
            SeekFrom::End(offset) => (i128::from(offset), 2),
        };
        Python::attach(|py| {
            self.stream
                .call_method1(py, "seek", (offset, whence))?
                .extract::<u64>(py)
        })
        .map_err(|error| keep(&self.error, error))
    }
}

/// Fill `buffer` from a Python binary stream, failing at a premature end.
fn read_exact(source: &Py<PyAny>, buffer: &mut [u8]) -> PyResult<()> {
    let mut filled = 0;
    while filled < buffer.len() {
        filled += Python::attach(|py| -> PyResult<usize> {
            let data = source.call_method1(py, "read", (buffer.len() - filled,))?;
            let data = data.cast_bound::<PyBytes>(py)?.as_bytes();
            if data.is_empty() {
                return Err(PyOSError::new_err("unexpected end of CHD source stream"));
            }
            buffer
                .get_mut(filled..filled + data.len())
                .ok_or_else(|| {
                    PyValueError::new_err("CHD source stream returned more data than requested")
                })?
                .copy_from_slice(data);
            Ok(data.len())
        })?;
    }
    Ok(())
}

type Writer = ChdWriter<BufWriter<PyWriter>>;

#[pyfunction]
#[pyo3(signature = (source, output, logical_bytes, geometry, codecs, metadata, workers=1))]
#[allow(clippy::too_many_arguments)]
pub(crate) fn write_chd(
    py: Python<'_>,
    source: Py<PyAny>,
    output: Py<PyAny>,
    logical_bytes: u64,
    geometry: (u32, u32),
    codecs: Vec<String>,
    metadata: Metadata,
    workers: usize,
) -> PyResult<()> {
    if !(1..=4).contains(&workers) || codecs.len() > 4 {
        return Err(PyValueError::new_err(
            "expected one to four workers and at most four codecs",
        ));
    }
    let (hunk_bytes, unit_bytes) = geometry;
    if logical_bytes == 0
        || unit_bytes == 0
        || hunk_bytes == 0
        || hunk_bytes > 0xff_ffff
        || !hunk_bytes.is_multiple_of(unit_bytes)
    {
        return Err(PyValueError::new_err("invalid CHD size or geometry"));
    }
    let codec_list = codecs
        .iter()
        .map(|tag| codec_type(tag))
        .collect::<PyResult<ArrayVec<_, 4>>>()?;
    let error = ErrorSlot::default();
    let result = py.detach(|| {
        let options = ChdWriteOptions::new(hunk_bytes, unit_bytes)
            .logical_bytes(logical_bytes)
            .compression(&codec_list);
        let output = PyWriter {
            stream: output,
            error: Arc::clone(&error),
        };
        let mut writer = ChdWriter::new(BufWriter::with_capacity(OUTPUT_BUFFER, output), options)
            .map_err(chd_error)?;
        for (tag, data, checksum) in metadata {
            writer
                .add_metadata(tag, data.as_slice(), checksum)
                .map_err(chd_error)?;
        }
        if workers == 1 || codec_list.is_empty() {
            write_serial(&source, &mut writer, logical_bytes, hunk_bytes as usize)?;
        } else {
            write_parallel(
                &source,
                &mut writer,
                logical_bytes,
                hunk_bytes as usize,
                workers,
            )?;
        }
        writer.finish().map_err(chd_error)?.flush()?;
        Ok(())
    });
    // An I/O error from the output stream is reported as the exception it raised.
    result.map_err(|other| take(&error).unwrap_or(other))
}

fn write_serial(
    source: &Py<PyAny>,
    writer: &mut Writer,
    mut remaining: u64,
    hunk_bytes: usize,
) -> PyResult<()> {
    let mut hunk = vec![0; hunk_bytes];
    while remaining > 0 {
        let length = remaining.min(hunk_bytes as u64) as usize;
        read_exact(source, &mut hunk[..length])?;
        writer.write_all(&hunk[..length])?;
        remaining -= length as u64;
    }
    Ok(())
}

fn write_parallel(
    source: &Py<PyAny>,
    writer: &mut Writer,
    mut remaining: u64,
    hunk_bytes: usize,
    workers: usize,
) -> PyResult<()> {
    let pool = rayon::ThreadPoolBuilder::new()
        .num_threads(workers - 1)
        .build()
        .map_err(|error| PyOSError::new_err(error.to_string()))?;
    let mut compressors = (0..workers)
        .map(|_| writer.compressor())
        .collect::<chd::Result<Vec<_>>>()
        .map_err(chd_error)?;
    let mut hunks = vec![vec![0; hunk_bytes]; workers];
    while remaining > 0 {
        let mut count = 0;
        for hunk in &mut hunks {
            if remaining == 0 {
                break;
            }
            let length = remaining.min(hunk_bytes as u64) as usize;
            read_exact(source, &mut hunk[..length])?;
            hunk[length..].fill(0);
            remaining -= length as u64;
            count += 1;
        }
        let (first_compressor, rest) = compressors[..count]
            .split_first_mut()
            .expect("nonempty batch");
        let mut batch = Vec::new();
        let first = pool.in_place_scope(|scope| {
            scope.spawn(|_| {
                batch = rest
                    .par_iter_mut()
                    .zip(&hunks[1..count])
                    .map(|(compressor, hunk)| compressor.compress(hunk))
                    .collect::<Vec<_>>();
            });
            first_compressor.compress(&hunks[0])
        });
        for hunk in std::iter::once(first).chain(batch) {
            writer
                .write_compressed_hunk(hunk.map_err(chd_error)?)
                .map_err(chd_error)?;
        }
    }
    Ok(())
}
