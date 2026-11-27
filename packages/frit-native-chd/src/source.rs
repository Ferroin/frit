// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

use std::fs::File;
use std::io::{self, Read, Seek, SeekFrom};
use std::sync::Mutex;

use pyo3::prelude::*;
use pyo3::types::{PyAny, PyBytes};

/// Read at a logical offset without sharing a cursor across decoders.
pub(crate) enum Source {
    File(Mutex<File>),
    // The Python reader owns the stream adapter. Its weak reference here lets
    // Python collect a stream whose callbacks refer back to the reader.
    Python(Py<PyAny>),
}

impl Source {
    pub(crate) fn len(&self) -> io::Result<u64> {
        match self {
            Self::File(file) => Ok(file
                .lock()
                .map_err(|_| io::Error::other("CHD source lock poisoned"))?
                .metadata()?
                .len()),
            Self::Python(stream) => {
                Python::attach(|py| stream.call0(py)?.call_method0(py, "size")?.extract(py))
                    .map_err(io::Error::other)
            }
        }
    }

    pub(crate) fn read_at(&self, offset: u64, buffer: &mut [u8]) -> io::Result<usize> {
        match self {
            Self::File(file) => {
                let mut file = file
                    .lock()
                    .map_err(|_| io::Error::other("CHD source lock poisoned"))?;
                file.seek(SeekFrom::Start(offset))?;
                file.read(buffer)
            }
            Self::Python(stream) => Python::attach(|py| {
                let result =
                    stream
                        .call0(py)?
                        .call_method1(py, "read_at", (offset, buffer.len()))?;
                let data = result.cast_bound::<PyBytes>(py)?.as_bytes();
                buffer
                    .get_mut(..data.len())
                    .ok_or_else(|| {
                        pyo3::exceptions::PyValueError::new_err(
                            "CHD source returned more data than requested",
                        )
                    })?
                    .copy_from_slice(data);
                Ok(data.len())
            })
            .map_err(|error: PyErr| io::Error::other(error)),
        }
    }

    pub(crate) fn read_exact_at(&self, mut offset: u64, mut buffer: &mut [u8]) -> io::Result<()> {
        while !buffer.is_empty() {
            match self.read_at(offset, buffer) {
                Ok(0) => return Err(io::ErrorKind::UnexpectedEof.into()),
                Ok(count) => {
                    offset = offset
                        .checked_add(count as u64)
                        .ok_or(io::ErrorKind::InvalidInput)?;
                    buffer = &mut buffer[count..];
                }
                Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                Err(error) => return Err(error),
            }
        }
        Ok(())
    }
}

pub(crate) fn python_error(error: io::Error) -> PyErr {
    if error.get_ref().is_some_and(|cause| cause.is::<PyErr>()) {
        let cause = error.into_inner().expect("Python error cause");
        *cause.downcast::<PyErr>().expect("Python exception")
    } else {
        error.into()
    }
}

pub(crate) struct Cursor<'a> {
    pub(crate) source: &'a Source,
    pub(crate) position: u64,
    pub(crate) size: u64,
    pub(crate) error: Option<io::Error>,
}

impl Read for Cursor<'_> {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        match self.source.read_at(self.position, buffer) {
            Ok(count) => {
                self.position = self
                    .position
                    .checked_add(count as u64)
                    .ok_or(io::ErrorKind::InvalidInput)?;
                Ok(count)
            }
            Err(error) => {
                let kind = error.kind();
                self.error = Some(error);
                Err(kind.into())
            }
        }
    }
}

impl Seek for Cursor<'_> {
    fn seek(&mut self, from: SeekFrom) -> io::Result<u64> {
        self.position = match from {
            SeekFrom::Start(offset) => Some(offset),
            SeekFrom::Current(offset) => self.position.checked_add_signed(offset),
            SeekFrom::End(offset) => self.size.checked_add_signed(offset),
        }
        .ok_or(io::ErrorKind::InvalidInput)?;
        Ok(self.position)
    }
}
