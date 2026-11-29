// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

use pyo3::exceptions::{PyOverflowError, PyTypeError, PyValueError};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyInt};
use std::{ffi::c_int, io, thread};

const EDC_TABLE: [u32; 256] = edc_table();
const ECC_TABLES: ([u8; 256], [u8; 256]) = ecc_tables();

const fn edc_table() -> [u32; 256] {
    let mut table = [0; 256];
    let mut index = 0;
    while index < table.len() {
        let mut value = index as u32;
        let mut bits = 8;
        while bits != 0 {
            value = (value >> 1) ^ if value & 1 != 0 { 0xd801_8001 } else { 0 };
            bits -= 1;
        }
        table[index] = value;
        index += 1;
    }
    table
}

fn edc(data: &[u8], mut value: u32) -> u32 {
    for &byte in data {
        value = (value >> 8) ^ EDC_TABLE[((value ^ u32::from(byte)) & 0xff) as usize];
    }
    value
}

const fn ecc_tables() -> ([u8; 256], [u8; 256]) {
    let mut forward = [0; 256];
    let mut backward = [0; 256];
    let mut index = 0;
    while index < forward.len() {
        let value = index as u8;
        let product = (value << 1) ^ if value & 0x80 != 0 { 0x1d } else { 0 };
        forward[index] = product;
        backward[index ^ product as usize] = value;
        index += 1;
    }
    (forward, backward)
}

fn parity(
    sector: &mut [u8; 2352],
    offset: usize,
    major_count: usize,
    minor_count: usize,
    major_multiplier: usize,
    minor_step: usize,
) {
    // ECMA-130 Annex A. Each column has two parity bytes.
    let (data, dest) = sector.split_at_mut(offset);
    let data = &data[0x0c..];
    let (forward, backward) = &ECC_TABLES;
    for major in 0..major_count {
        let mut index = (major >> 1) * major_multiplier + (major & 1);
        let mut a = 0;
        let mut b = 0;
        for _ in 0..minor_count {
            let value = data[index];
            a = forward[usize::from(a ^ value)];
            b ^= value;
            index += minor_step;
            if index >= data.len() {
                index -= data.len();
            }
        }
        a = backward[usize::from(forward[usize::from(a)] ^ b)];
        dest[major] = a;
        dest[major + major_count] = a ^ b;
    }
}

#[derive(Clone, Copy)]
enum SectorKind {
    Mode1,
    Mode2Form1,
    Mode2Form2,
}

impl SectorKind {
    fn widths(self) -> (usize, usize) {
        match self {
            Self::Mode1 => (2051, 2352),
            Self::Mode2Form1 => (2052, 2336),
            Self::Mode2Form2 => (2328, 2336),
        }
    }

    fn restore(self, payload: &[u8], output: &mut [u8]) {
        let (input_width, output_width) = self.widths();
        let mut sector = [0; 2352];
        for (source, dest) in payload
            .chunks_exact(input_width)
            .zip(output.chunks_exact_mut(output_width))
        {
            let output_start = match self {
                Self::Mode1 => {
                    sector[1..0x0b].fill(0xff);
                    sector[0x0c..0x0f].copy_from_slice(&source[..3]);
                    sector[0x0f] = 1;
                    sector[0x10..0x810].copy_from_slice(&source[3..]);
                    let checksum = edc(&sector[..0x810], 0);
                    sector[0x810..0x814].copy_from_slice(&checksum.to_le_bytes());
                    0
                }
                Self::Mode2Form1 | Self::Mode2Form2 => {
                    // Parity uses a zero header. ECM omits the sync and header from the output.
                    sector[0x10..0x14].copy_from_slice(&source[..4]);
                    let end = 0x14 + input_width;
                    sector[0x14..end].copy_from_slice(source);
                    let checksum = edc(&sector[0x10..end], 0);
                    sector[end..end + 4].copy_from_slice(&checksum.to_le_bytes());
                    0x10
                }
            };
            if !matches!(self, Self::Mode2Form2) {
                parity(&mut sector, 0x81c, 86, 24, 2, 86);
                parity(&mut sector, 0x8c8, 52, 43, 86, 88);
            }
            dest.copy_from_slice(&sector[output_start..]);
        }
    }

    fn decode(
        self,
        payload: &[u8],
        output: &mut [u8],
        checksum: u32,
        threads: usize,
    ) -> io::Result<u32> {
        let (input_width, output_width) = self.widths();
        let sectors = payload.len() / input_width;
        // Allow one thread per 32 sectors to limit the cost of starting workers.
        let threads = threads.min(sectors / 32);
        if threads <= 1 {
            self.restore(payload, output);
        } else {
            let chunk_size = sectors.div_ceil(threads);
            let mut chunks = payload
                .chunks(chunk_size * input_width)
                .zip(output.chunks_mut(chunk_size * output_width));
            let caller = chunks.next().unwrap();
            thread::scope(|scope| {
                for (source, dest) in chunks {
                    thread::Builder::new()
                        .spawn_scoped(scope, move || self.restore(source, dest))?;
                }
                self.restore(caller.0, caller.1);
                Ok::<_, io::Error>(())
            })?;
        }
        // The image EDC covers reconstructed bytes in stream order.
        Ok(edc(output, checksum))
    }
}

// Cython's C integer arguments also accepted numeric objects implementing __int__.
fn numeric_int<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyInt>> {
    if let Ok(integer) = value.cast::<PyInt>() {
        return Ok(integer.clone());
    }
    // SAFETY: value is a live Python object. PyNumber_Long returns an owned integer or an exception.
    unsafe {
        if ffi::PyNumber_Check(value.as_ptr()) == 0 {
            return Err(PyTypeError::new_err("an integer is required"));
        }
        Bound::from_owned_ptr_or_err(value.py(), ffi::PyNumber_Long(value.as_ptr()))?
            .cast_into()
            .map_err(Into::into)
    }
}

fn record_kind(value: &Bound<'_, PyAny>) -> PyResult<c_int> {
    numeric_int(value)?
        .extract()
        .map_err(|_| PyOverflowError::new_err("Python int too large to convert to C int"))
}

fn running_checksum(value: &Bound<'_, PyAny>) -> PyResult<u32> {
    let value = numeric_int(value)?;
    value.extract().map_err(|_| {
        let mut overflow = 0;
        // SAFETY: value is a live Python integer, and overflow is writable.
        let integer = unsafe { ffi::PyLong_AsLongLongAndOverflow(value.as_ptr(), &mut overflow) };
        let message = if overflow < 0 || overflow == 0 && integer < 0 {
            "can't convert negative value to uint32_t"
        } else if overflow > 0 {
            "Python int too large to convert to C unsigned long"
        } else {
            "value too large to convert to uint32_t"
        };
        PyOverflowError::new_err(message)
    })
}

/// Decode complete ECM v1 record elements and update the running image EDC.
///
/// threads is an upper bound including the calling thread and must be positive.
#[pyfunction]
#[pyo3(signature = (kind, payload, checksum = 0, *, threads = 1))]
fn decode_batch<'py>(
    py: Python<'py>,
    #[pyo3(from_py_with = record_kind)] kind: c_int,
    payload: &Bound<'py, PyBytes>,
    #[pyo3(from_py_with = running_checksum)] mut checksum: u32,
    threads: usize,
) -> PyResult<(Bound<'py, PyBytes>, u32)> {
    if !payload.as_any().is_exact_instance_of::<PyBytes>() {
        return Err(PyTypeError::new_err(format!(
            "Argument 'payload' has incorrect type (expected bytes, got {})",
            payload.get_type().name()?,
        )));
    }
    if threads == 0 {
        return Err(PyValueError::new_err("Thread count must be positive"));
    }
    let source = payload.as_bytes();
    let kind = match kind {
        0 => return Ok((payload.clone(), py.detach(|| edc(source, checksum)))),
        1 => SectorKind::Mode1,
        2 => SectorKind::Mode2Form1,
        3 => SectorKind::Mode2Form2,
        _ => return Err(PyValueError::new_err("Invalid ECM record kind")),
    };
    let (input_width, output_width) = kind.widths();
    if !source.len().is_multiple_of(input_width) {
        return Err(PyValueError::new_err("Incomplete ECM sector"));
    }
    let size = (source.len() / input_width)
        .checked_mul(output_width)
        .filter(|&size| size <= isize::MAX as usize)
        .ok_or_else(|| PyOverflowError::new_err("Decoded ECM batch is too large"))?;
    let result = PyBytes::new_with(py, size, |dest| {
        checksum = py.detach(|| kind.decode(source, dest, checksum, threads))?;
        Ok(())
    })?;
    Ok((result, checksum))
}

#[pymodule(gil_used = false)]
fn _ecm(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(decode_batch, module)?)
}
