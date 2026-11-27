// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

use std::fs::{File, OpenOptions};
use std::io::{BufReader, BufWriter, Read, Write};
use std::path::PathBuf;

use arrayvec::ArrayVec;
use chd::header::CodecType;
use chd::write::{ChdWriteOptions, ChdWriter};
use pyo3::exceptions::{PyOSError, PyValueError};
use pyo3::prelude::*;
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

#[pyfunction]
#[pyo3(signature = (source, output, geometry, codecs, metadata, workers=1))]
pub(crate) fn write_chd(
    py: Python<'_>,
    source: PathBuf,
    output: PathBuf,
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
    let codec_list = codecs
        .iter()
        .map(|tag| codec_type(tag))
        .collect::<PyResult<ArrayVec<_, 4>>>()?;
    py.detach(|| {
        let (hunk_bytes, unit_bytes) = geometry;
        let file = File::open(source)?;
        let size = file.metadata()?.len();
        if size == 0
            || unit_bytes == 0
            || hunk_bytes == 0
            || hunk_bytes > 0xff_ffff
            || !hunk_bytes.is_multiple_of(unit_bytes)
        {
            return Err(PyValueError::new_err("invalid CHD size or geometry"));
        }
        let options = ChdWriteOptions::new(hunk_bytes, unit_bytes)
            .logical_bytes(size)
            .compression(&codec_list);
        let mut input = BufReader::new(file);
        let file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(output)?;
        let mut writer = ChdWriter::new(BufWriter::new(file), options).map_err(chd_error)?;
        for (tag, data, checksum) in metadata {
            writer
                .add_metadata(tag, data.as_slice(), checksum)
                .map_err(chd_error)?;
        }
        if workers == 1 || codec_list.is_empty() {
            std::io::copy(&mut input, &mut writer)?;
        } else {
            write_parallel(&mut input, &mut writer, size, hunk_bytes as usize, workers)?;
        }
        writer.finish().map_err(chd_error)?.flush()?;
        Ok(())
    })
}

fn write_parallel(
    input: &mut impl Read,
    writer: &mut ChdWriter<BufWriter<File>>,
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
            input.read_exact(&mut hunk[..length])?;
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
