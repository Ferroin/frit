// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

use std::fs::{File, OpenOptions};
use std::io::{BufReader, BufWriter, Read, Write};
use std::path::PathBuf;

use arrayvec::ArrayVec;
use chd::Chd;
use chd::header::{CodecType, Version};
use chd::map::{CompressionTypeLegacy, CompressionTypeV5, MapEntry};
use chd::write::{ChdWriteOptions, ChdWriter};
use pyo3::exceptions::{PyIndexError, PyOSError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyModule};
use rayon::prelude::*;

fn chd_error(error: chd::Error) -> PyErr {
    PyOSError::new_err(error.to_string())
}

struct Image {
    chd: Chd<BufReader<File>>,
    parent: Option<Box<Image>>,
    parent_hunk: Vec<u8>,
    has_av: bool,
}

enum Location {
    Stored,
    Local(u64),
    Parent(u64),
}

impl Image {
    fn open(path: PathBuf, parent: Option<Box<Self>>) -> PyResult<Self> {
        // Resolve parent ranges here so reads can span different hunk geometries.
        let chd = Chd::open(BufReader::new(File::open(path)?), None).map_err(chd_error)?;
        let header = chd.header();
        if !matches!(
            header.version(),
            Version::ChdV3 | Version::ChdV4 | Version::ChdV5
        ) {
            return Err(PyValueError::new_err("expected a V3–V5 CHD"));
        }
        let parent = if header.has_parent() {
            let image = parent.ok_or_else(|| chd_error(chd::Error::RequiresParent))?;
            let candidate = image.chd.header();
            if header
                .parent_sha1()
                .is_some_and(|digest| digest != [0; 20] && Some(digest) != candidate.sha1())
                || header
                    .parent_md5()
                    .is_some_and(|digest| digest != [0; 16] && Some(digest) != candidate.md5())
            {
                return Err(chd_error(chd::Error::InvalidParent));
            }
            Some(image)
        } else {
            None
        };
        let has_av = header
            .codecs()
            .into_iter()
            .flatten()
            .any(|tag| matches!(tag, CodecType::AV | CodecType::AVHuffV5));
        Ok(Self {
            chd,
            parent,
            parent_hunk: Vec::new(),
            has_av,
        })
    }

    fn location(&self, index: u32) -> chd::Result<Location> {
        let header = self.chd.header();
        let entry = self
            .chd
            .map()
            .get_entry(index as usize)
            .ok_or(chd::Error::HunkOutOfRange)?;
        Ok(match entry {
            MapEntry::LegacyEntry(entry) => match entry.hunk_type()? {
                CompressionTypeLegacy::SelfHunk => Location::Local(entry.block_offset()),
                CompressionTypeLegacy::ParentHunk => Location::Parent(
                    entry
                        .block_offset()
                        .checked_mul(u64::from(header.hunk_size()))
                        .ok_or(chd::Error::InvalidData)?,
                ),
                _ => Location::Stored,
            },
            MapEntry::V5Compressed(entry) => match entry.hunk_type()? {
                CompressionTypeV5::CompressionSelf => Location::Local(entry.block_offset()),
                CompressionTypeV5::CompressionParent => Location::Parent(
                    entry
                        .block_offset()
                        .checked_mul(u64::from(header.unit_bytes()))
                        .ok_or(chd::Error::InvalidData)?,
                ),
                _ => Location::Stored,
            },
            MapEntry::V5Uncompressed(entry) if entry.block_offset() == 0 && header.has_parent() => {
                Location::Parent(u64::from(index) * u64::from(header.hunk_size()))
            }
            MapEntry::V5Uncompressed(_) => Location::Stored,
        })
    }

    fn read_hunk(
        &mut self,
        mut index: u32,
        compressed: &mut Vec<u8>,
        output: &mut [u8],
    ) -> chd::Result<()> {
        // A valid self-reference chain cannot visit more entries than the map contains.
        for _ in 0..self.chd.header().hunk_count() {
            match self.location(index)? {
                Location::Local(target) => {
                    index = u32::try_from(target).map_err(|_| chd::Error::HunkOutOfRange)?
                }
                Location::Parent(offset) => return self.read_parent(offset, compressed, output),
                Location::Stored => {
                    if self.has_av {
                        output.fill(0);
                    }
                    self.chd.hunk(index)?.read_hunk_in(compressed, output)?;
                    return Ok(());
                }
            }
        }
        Err(chd::Error::InvalidData)
    }

    fn read_parent(
        &mut self,
        offset: u64,
        compressed: &mut Vec<u8>,
        output: &mut [u8],
    ) -> chd::Result<()> {
        let parent = self.parent.as_mut().ok_or(chd::Error::RequiresParent)?;
        let header = parent.chd.header();
        let size = u64::from(header.hunk_size());
        let end = offset
            .checked_add(output.len() as u64)
            .ok_or(chd::Error::HunkOutOfRange)?;
        if size == 0 || end > size * u64::from(header.hunk_count()) {
            return Err(chd::Error::HunkOutOfRange);
        }
        if output.len() as u64 == size && offset.is_multiple_of(size) {
            return parent.read_hunk((offset / size) as u32, compressed, output);
        }
        self.parent_hunk.resize(size as usize, 0);
        let mut position = offset;
        let mut rest = output;
        while !rest.is_empty() {
            parent.read_hunk((position / size) as u32, compressed, &mut self.parent_hunk)?;
            let start = (position % size) as usize;
            let count = rest.len().min(self.parent_hunk.len() - start);
            let (head, tail) = rest.split_at_mut(count);
            head.copy_from_slice(&self.parent_hunk[start..start + count]);
            position += count as u64;
            rest = tail;
        }
        Ok(())
    }
}

#[pyclass]
struct Reader {
    image: Option<Image>,
    hunk_count: u32,
    hunk_bytes: u32,
    logical_bytes: u64,
    compressed: Vec<u8>,
    decoded: Vec<u8>,
}

#[pymethods]
impl Reader {
    #[new]
    #[pyo3(signature = (path, parents=Vec::new()))]
    fn new(py: Python<'_>, path: PathBuf, parents: Vec<PathBuf>) -> PyResult<Self> {
        py.detach(|| {
            let mut parent = None;
            for ancestor in parents.into_iter().rev() {
                parent = Some(Box::new(Image::open(ancestor, parent)?));
            }
            let image = Image::open(path, parent)?;
            let decoded = image.chd.get_hunksized_buffer();
            Ok(Self {
                hunk_count: image.chd.header().hunk_count(),
                hunk_bytes: image.chd.header().hunk_size(),
                logical_bytes: image.chd.header().logical_bytes(),
                image: Some(image),
                compressed: Vec::new(),
                decoded,
            })
        })
    }

    #[getter]
    fn hunk_bytes(&self) -> u32 {
        self.hunk_bytes
    }

    #[getter]
    fn hunk_count(&self) -> u32 {
        self.hunk_count
    }

    #[getter]
    fn logical_bytes(&self) -> u64 {
        self.logical_bytes
    }

    fn close(&mut self) {
        self.image = None;
        self.compressed = Vec::new();
        self.decoded = Vec::new();
    }

    fn read_hunk<'py>(&mut self, py: Python<'py>, index: i64) -> PyResult<Bound<'py, PyBytes>> {
        if index < 0 || index >= i64::from(self.hunk_count) {
            return Err(PyIndexError::new_err("CHD hunk index out of range"));
        }
        let image = self
            .image
            .as_mut()
            .ok_or_else(|| PyValueError::new_err("CHD reader is closed"))?;
        py.detach(|| image.read_hunk(index as u32, &mut self.compressed, &mut self.decoded))
            .map_err(chd_error)?;
        Ok(PyBytes::new(py, &self.decoded))
    }
}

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
fn write_chd(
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
        if size == 0 || unit_bytes == 0 || hunk_bytes == 0 || !hunk_bytes.is_multiple_of(unit_bytes)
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

#[pymodule]
fn _chd_rust(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Reader>()?;
    module.add_function(wrap_pyfunction!(write_chd, module)?)?;
    Ok(())
}
