// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

use std::fs::File;
use std::io::{self, Read, Seek, SeekFrom};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use chd::Error;
use chd::codecs::{
    AVHuffCodec, CdFlacCodec, CdLzmaCodec, CdZlibCodec, CdZstdCodec, CodecImplementation,
    CompressionCodec, HuffmanCodec, LzmaCodec, RawFlacCodec, ZlibCodec, ZstdCodec,
};
use chd::header::{CodecType, Header, Version};
use chd::map::{CompressionTypeV5, Map, MapEntry};
use crc::{CRC_16_IBM_3740, CRC_32_ISO_HDLC, Crc};
use pyo3::exceptions::{PyIndexError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;

use crate::chd_error;
use crate::source::{Cursor, Source, python_error};

const CRC16: Crc<u16> = Crc::<u16>::new(&CRC_16_IBM_3740);
const CRC32: Crc<u32> = Crc::<u32>::new(&CRC_32_ISO_HDLC);

struct ParsedImage {
    source: Source,
    header: Header,
    map: HunkMap,
    parent: Option<Arc<ParsedImage>>,
}

#[derive(Clone, Copy)]
enum Checksum {
    None,
    Crc16(u16),
    Crc32(u32),
}

impl Checksum {
    fn verify(self, hunk: &[u8]) -> chd::Result<()> {
        match self {
            Self::Crc16(expected) if CRC16.checksum(hunk) != expected => {
                Err(Error::DecompressionError)
            }
            Self::Crc32(expected) if CRC32.checksum(hunk) != expected => {
                Err(Error::DecompressionError)
            }
            _ => Ok(()),
        }
    }
}

#[derive(Clone, Copy)]
enum Location {
    Stored {
        offset: u64,
        bytes: u32,
        codec: Option<usize>,
        checksum: Checksum,
    },
    Local(u64),
    Parent(u64),
    Mini(u64, Checksum),
    Zero,
}

impl ParsedImage {
    fn open(source: Source, parent: Option<Arc<Self>>) -> PyResult<Self> {
        let size = source.len().map_err(python_error)?;
        let mut input = Cursor {
            source: &source,
            position: 0,
            size,
            error: None,
        };
        let result = catch_unwind(AssertUnwindSafe(|| parse_layout(&mut input)))
            .unwrap_or(Err(Error::InvalidData));
        let (header, map) = result.map_err(|error| {
            input
                .error
                .take()
                .map_or_else(|| chd_error(error), python_error)
        })?;
        let parent = if header.has_parent() {
            let image = parent.ok_or_else(|| chd_error(Error::RequiresParent))?;
            if header
                .parent_sha1()
                .is_some_and(|sha| sha != [0; 20] && Some(sha) != image.header.sha1())
                || header
                    .parent_md5()
                    .is_some_and(|md5| md5 != [0; 16] && Some(md5) != image.header.md5())
            {
                return Err(chd_error(Error::InvalidParent));
            }
            Some(image)
        } else {
            None
        };
        Ok(Self {
            source,
            header,
            map,
            parent,
        })
    }

    fn location(&self, index: u32) -> chd::Result<Location> {
        use CompressionTypeV5 as V5;
        let map = match &self.map {
            HunkMap::Legacy(entries) => {
                return entries
                    .get(index as usize)
                    .copied()
                    .ok_or(Error::HunkOutOfRange);
            }
            HunkMap::V5(map) => map,
        };
        let entry = map.get_entry(index as usize).ok_or(Error::HunkOutOfRange)?;
        let size = self.header.hunk_size();
        Ok(match entry {
            MapEntry::LegacyEntry(_) => return Err(Error::InvalidData),
            MapEntry::V5Compressed(entry) => {
                let offset = entry.block_offset();
                let kind = entry.hunk_type()?;
                match kind {
                    V5::CompressionSelf => Location::Local(offset),
                    V5::CompressionParent => Location::Parent(
                        offset
                            .checked_mul(u64::from(self.header.unit_bytes()))
                            .ok_or(Error::InvalidData)?,
                    ),
                    V5::CompressionType0
                    | V5::CompressionType1
                    | V5::CompressionType2
                    | V5::CompressionType3
                    | V5::CompressionNone => Location::Stored {
                        offset,
                        bytes: entry.block_size(),
                        codec: match kind as usize {
                            slot @ 0..=3 => Some(slot),
                            _ => None,
                        },
                        checksum: Checksum::Crc16(entry.hunk_crc()),
                    },
                    _ => return Err(Error::InvalidData),
                }
            }
            MapEntry::V5Uncompressed(entry) => match entry.block_offset() {
                0 if self.header.has_parent() => {
                    Location::Parent(u64::from(index) * u64::from(size))
                }
                0 => Location::Zero,
                offset => Location::Stored {
                    offset,
                    bytes: size,
                    codec: None,
                    checksum: Checksum::None,
                },
            },
        })
    }
}

enum HunkMap {
    V5(Map),
    Legacy(Vec<Location>),
}

impl HunkMap {
    fn len(&self) -> usize {
        match self {
            Self::V5(map) => map.len(),
            Self::Legacy(map) => map.len(),
        }
    }
}

// V3 and V4 entries carry an explicit no-CRC flag. Parse that flag along
// with the locations because the crate's legacy map API omits it.
fn legacy_map(header: &Header, input: &mut Cursor<'_>) -> chd::Result<Vec<Location>> {
    let count = header.hunk_count() as usize;
    let map_size = count.checked_mul(16).ok_or(Error::InvalidData)?;
    let start = u64::from(header.len());
    if start + map_size as u64 + 16 > input.size {
        return Err(Error::InvalidData);
    }
    input.seek(SeekFrom::Start(start))?;
    let mut bytes = vec![0; map_size];
    input.read_exact(&mut bytes)?;
    let mut cookie = [0; 16];
    input.read_exact(&mut cookie)?;
    if &cookie != b"EndOfListCookie\0" {
        return Err(Error::InvalidFile);
    }
    let size = header.hunk_size();
    bytes
        .as_chunks::<16>()
        .0
        .iter()
        .map(|entry| {
            let offset = u64::from_be_bytes(entry[..8].try_into().expect("legacy map offset"));
            let flags = entry[15];
            let checksum = if flags & 0x10 == 0 {
                Checksum::Crc32(u32::from_be_bytes(
                    entry[8..12].try_into().expect("legacy map CRC"),
                ))
            } else {
                Checksum::None
            };
            Ok(match flags & 0xf {
                kind @ (1 | 2) => {
                    let (bytes, codec) = if kind == 1 {
                        (
                            u32::from_be_bytes([0, entry[14], entry[12], entry[13]]),
                            Some(0),
                        )
                    } else {
                        (size, None)
                    };
                    if offset
                        .checked_add(u64::from(bytes))
                        .is_none_or(|end| end > input.size)
                    {
                        return Err(Error::InvalidFile);
                    }
                    Location::Stored {
                        offset,
                        bytes,
                        codec,
                        checksum,
                    }
                }
                3 => Location::Mini(offset, checksum),
                4 => Location::Local(offset),
                5 => Location::Parent(
                    offset
                        .checked_mul(u64::from(size))
                        .ok_or(Error::InvalidData)?,
                ),
                _ => return Err(Error::UnsupportedFormat),
            })
        })
        .collect()
}

fn parse_layout(input: &mut Cursor<'_>) -> chd::Result<(Header, HunkMap)> {
    let header = Header::try_read_header(input)?;
    if !matches!(
        header.version(),
        Version::ChdV3 | Version::ChdV4 | Version::ChdV5
    ) {
        return Err(Error::UnsupportedVersion);
    }
    if header.hunk_size() == 0 || header.hunk_size() > 0x00ff_ffff {
        return Err(Error::InvalidData);
    }
    if let Header::V5Header(v5) = &header {
        if v5.unit_bytes == 0 || !v5.hunk_bytes.is_multiple_of(v5.unit_bytes) {
            return Err(Error::InvalidData);
        }
        let available = input
            .size
            .checked_sub(v5.map_offset)
            .ok_or(Error::InvalidData)?;
        if header.is_compressed() {
            input.seek(SeekFrom::Start(v5.map_offset))?;
            let mut prefix = [0; 16];
            input.read_exact(&mut prefix)?;
            let bytes = u64::from(u32::from_be_bytes(
                prefix[..4].try_into().expect("map size"),
            ));
            if bytes + 16 > available || u64::from(v5.hunk_count) > 1024 * bytes {
                return Err(Error::InvalidData);
            }
        } else if u64::from(v5.hunk_count) * 4 > available {
            return Err(Error::InvalidData);
        }
        let map = Map::try_read_map(&header, input)?;
        Ok((header, HunkMap::V5(map)))
    } else {
        let map = legacy_map(&header, input)?;
        Ok((header, HunkMap::Legacy(map)))
    }
}

struct CachedRead {
    owner: Arc<ParsedImage>,
    offset: u64,
    bytes: Vec<u8>,
}

struct HunkDecoder {
    image: Arc<ParsedImage>,
    parent: Option<Box<HunkDecoder>>,
    codecs: [Option<Box<dyn CompressionCodec>>; 4],
    compressed: Vec<u8>,
    parent_hunk: Vec<u8>,
}

enum ReadError {
    Chd(Error),
    Io(io::Error),
}

impl From<Error> for ReadError {
    fn from(error: Error) -> Self {
        Self::Chd(error)
    }
}

impl From<io::Error> for ReadError {
    fn from(error: io::Error) -> Self {
        Self::Io(error)
    }
}

impl ReadError {
    fn into_pyerr(self) -> PyErr {
        match self {
            Self::Chd(error) => chd_error(error),
            Self::Io(error) if error.kind() == io::ErrorKind::UnexpectedEof => {
                chd_error(Error::ReadError)
            }
            Self::Io(error) => python_error(error),
        }
    }

    fn is_bad_hunk(&self) -> bool {
        matches!(self, Self::Chd(_))
            || matches!(self, Self::Io(error) if error.kind() == io::ErrorKind::UnexpectedEof)
    }
}

impl HunkDecoder {
    fn new(image: Arc<ParsedImage>) -> Self {
        let parent = image
            .parent
            .as_ref()
            .map(|parent| Box::new(Self::new(Arc::clone(parent))));
        Self {
            image,
            parent,
            codecs: Default::default(),
            compressed: Vec::new(),
            parent_hunk: Vec::new(),
        }
    }

    fn decode(&mut self, index: u32, cached: Option<&CachedRead>) -> Result<Vec<u8>, ReadError> {
        let mut output = vec![0; self.image.header.hunk_size() as usize];
        self.read_hunk(index, &mut output, cached)?;
        Ok(output)
    }

    fn read_hunk(
        &mut self,
        mut index: u32,
        output: &mut [u8],
        cached: Option<&CachedRead>,
    ) -> Result<(), ReadError> {
        // A valid chain cannot visit more entries than the map contains.
        for _ in 0..self.image.map.len() {
            match self.image.location(index)? {
                Location::Local(target) => {
                    index = u32::try_from(target).map_err(|_| Error::HunkOutOfRange)?
                }
                Location::Parent(offset) => return self.read_parent(offset, output, cached),
                Location::Zero => {
                    output.fill(0);
                    return Ok(());
                }
                Location::Mini(value, checksum) => {
                    let pattern = value.to_be_bytes();
                    for chunk in output.chunks_mut(pattern.len()) {
                        chunk.copy_from_slice(&pattern[..chunk.len()]);
                    }
                    return Ok(checksum.verify(output)?);
                }
                Location::Stored {
                    offset,
                    bytes,
                    codec,
                    checksum,
                } => {
                    if let Some(slot) = codec {
                        let tag =
                            self.image.header.codecs()[slot].ok_or(Error::UnsupportedFormat)?;
                        let decoder = &mut self.codecs[slot];
                        if decoder.is_none() {
                            *decoder = Some(make_codec(tag, self.image.header.hunk_size())?);
                        }
                        let decoder = decoder.as_mut().expect("initialized codec");
                        self.compressed.resize(bytes as usize, 0);
                        read_stored(&self.image, offset, &mut self.compressed, cached)?;
                        output.fill(0);
                        let result = catch_unwind(AssertUnwindSafe(|| {
                            decoder.decompress(&self.compressed, output)
                        }));
                        match result {
                            Ok(result) => {
                                let count = result?.total_out();
                                if !matches!(tag, CodecType::AV | CodecType::AVHuffV5)
                                    && count != output.len()
                                {
                                    return Err(Error::DecompressionError.into());
                                }
                            }
                            Err(_) => {
                                self.codecs[slot] = None;
                                return Err(Error::DecompressionError.into());
                            }
                        }
                    } else {
                        read_stored(&self.image, offset, output, cached)?;
                    }
                    return Ok(checksum.verify(output)?);
                }
            }
        }
        Err(Error::InvalidData.into())
    }

    fn read_parent(
        &mut self,
        offset: u64,
        output: &mut [u8],
        cached: Option<&CachedRead>,
    ) -> Result<(), ReadError> {
        let parent = self.parent.as_mut().ok_or(Error::RequiresParent)?;
        let size = u64::from(parent.image.header.hunk_size());
        let end = offset
            .checked_add(output.len() as u64)
            .ok_or(Error::HunkOutOfRange)?;
        if end > size * u64::from(parent.image.header.hunk_count()) {
            return Err(Error::HunkOutOfRange.into());
        }
        if output.len() as u64 == size && offset.is_multiple_of(size) {
            return parent.read_hunk((offset / size) as u32, output, cached);
        }
        self.parent_hunk.resize(size as usize, 0);
        let mut position = offset;
        let mut rest = output;
        while !rest.is_empty() {
            parent.read_hunk((position / size) as u32, &mut self.parent_hunk, cached)?;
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

fn read_stored(
    image: &ParsedImage,
    offset: u64,
    output: &mut [u8],
    cached: Option<&CachedRead>,
) -> io::Result<()> {
    if let Some(cache) = cached.filter(|cache| std::ptr::eq(image, Arc::as_ptr(&cache.owner)))
        && let Some(start) = offset
            .checked_sub(cache.offset)
            .and_then(|start| usize::try_from(start).ok())
        && let Some(end) = start.checked_add(output.len())
        && let Some(bytes) = cache.bytes.get(start..end)
    {
        output.copy_from_slice(bytes);
        Ok(())
    } else {
        image.source.read_exact_at(offset, output)
    }
}

fn make_codec(tag: CodecType, size: u32) -> chd::Result<Box<dyn CompressionCodec>> {
    use CodecType::*;
    Ok(match tag {
        None => return Err(Error::UnsupportedFormat),
        Zlib | ZlibPlus | ZLibV5 => Box::new(ZlibCodec::new(size)?),
        ZstdV5 => Box::new(ZstdCodec::new(size)?),
        LzmaV5 => Box::new(<LzmaCodec>::new(size)?),
        HuffV5 => Box::new(HuffmanCodec::new(size)?),
        FlacV5 => Box::new(RawFlacCodec::new(size)?),
        ZLibCdV5 => Box::new(CdZlibCodec::new(size)?),
        ZstdCdV5 => Box::new(CdZstdCodec::new(size)?),
        LzmaCdV5 => Box::new(CdLzmaCodec::new(size)?),
        FlacCdV5 => Box::new(CdFlacCodec::new(size)?),
        AV | AVHuffV5 => Box::new(AVHuffCodec::new(size)?),
    })
}

#[pyclass(module = "frit.native.chd._chd", skip_from_py_object)]
pub(crate) struct Image(Arc<ParsedImage>);

#[pymethods]
impl Image {
    #[new]
    fn new(
        py: Python<'_>,
        path: Option<PathBuf>,
        stream: Option<Py<PyAny>>,
        parent: Option<&Image>,
    ) -> PyResult<Self> {
        let parent = parent.map(|image| Arc::clone(&image.0));
        py.detach(|| {
            let source = match (path, stream) {
                (Some(path), None) => Source::File(Mutex::new(File::open(path)?)),
                (None, Some(stream)) => Source::Python(stream),
                _ => return Err(PyValueError::new_err("expected a path or stream")),
            };
            Ok(Self(Arc::new(ParsedImage::open(source, parent)?)))
        })
    }

    #[getter]
    fn version(&self) -> u32 {
        self.0.header.version() as u32
    }
    #[getter]
    fn hunk_bytes(&self) -> u32 {
        self.0.header.hunk_size()
    }
    #[getter]
    fn hunk_count(&self) -> u32 {
        self.0.header.hunk_count()
    }
    #[getter]
    fn logical_bytes(&self) -> u64 {
        self.0.header.logical_bytes()
    }
    #[getter]
    fn unit_bytes(&self) -> u32 {
        self.0.header.unit_bytes()
    }

    fn decoder(&self) -> Decoder {
        Decoder(HunkDecoder::new(Arc::clone(&self.0)))
    }

    fn prefetch(&self, py: Python<'_>, mut indices: Vec<u32>) -> PyResult<Option<Prefetch>> {
        py.detach(|| {
            indices.sort_unstable();
            indices.dedup();
            if indices.len() < 2 {
                return Ok(None);
            }
            let mut start = None;
            let mut end = 0;
            for index in indices {
                let Ok(Location::Stored { offset, bytes, .. }) = self.0.location(index) else {
                    return Ok(None);
                };
                if start.is_some() && offset != end {
                    return Ok(None);
                }
                start.get_or_insert(offset);
                end = offset
                    .checked_add(u64::from(bytes))
                    .ok_or_else(|| chd_error(Error::InvalidData))?;
            }
            let offset = start.expect("nonempty indices");
            if end - offset > 4 * 1024 * 1024 {
                return Ok(None);
            }
            let mut bytes = vec![0; (end - offset) as usize];
            match self.0.source.read_exact_at(offset, &mut bytes) {
                Ok(()) => Ok(Some(Prefetch(CachedRead {
                    owner: Arc::clone(&self.0),
                    offset,
                    bytes,
                }))),
                Err(error) if error.kind() == io::ErrorKind::UnexpectedEof => Ok(None),
                Err(error) => Err(python_error(error)),
            }
        })
    }
}

#[pyclass(frozen, module = "frit.native.chd._chd", skip_from_py_object)]
pub(crate) struct Prefetch(CachedRead);

#[pyclass(module = "frit.native.chd._chd", skip_from_py_object)]
pub(crate) struct Decoder(HunkDecoder);

#[pymethods]
impl Decoder {
    fn read_hunk<'py>(&mut self, py: Python<'py>, index: u32) -> PyResult<Bound<'py, PyBytes>> {
        if index >= self.0.image.header.hunk_count() {
            return Err(PyIndexError::new_err("CHD hunk index out of range"));
        }
        let data = py
            .detach(|| self.0.decode(index, None))
            .map_err(ReadError::into_pyerr)?;
        Ok(PyBytes::new(py, &data))
    }

    fn read_hunks(
        &mut self,
        py: Python<'_>,
        requests: Vec<(u32, Option<u16>)>,
        cached: Option<&Prefetch>,
    ) -> PyResult<Vec<Option<Py<PyBytes>>>> {
        let result = py
            .detach(|| {
                requests
                    .into_iter()
                    .map(|(index, expected)| {
                        match self.0.decode(index, cached.map(|cache| &cache.0)) {
                            Ok(bytes)
                                if expected.is_some_and(|crc| CRC16.checksum(&bytes) != crc) =>
                            {
                                Ok(None)
                            }
                            Ok(bytes) => Ok(Some(bytes)),
                            Err(error) if error.is_bad_hunk() => Ok(None),
                            Err(error) => Err(error),
                        }
                    })
                    .collect::<Result<Vec<_>, _>>()
            })
            .map_err(ReadError::into_pyerr)?;
        Ok(result
            .into_iter()
            .map(|bytes| bytes.map(|data| PyBytes::new(py, &data).unbind()))
            .collect())
    }
}
