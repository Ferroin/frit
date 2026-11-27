// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

use chd::huffman::Huffman8BitEncoder;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

type PythonColumns<'py> = (
    Bound<'py, PyBytes>,
    Bound<'py, PyBytes>,
    Bound<'py, PyBytes>,
    Bound<'py, PyBytes>,
);

#[pyfunction]
pub(crate) fn decode_map<'py>(
    py: Python<'py>,
    data: &[u8],
    hunk_count: i64,
    hunk_bytes: i64,
    unit_bytes: i64,
    codec_count: i64,
) -> PyResult<Option<PythonColumns<'py>>> {
    if hunk_count < 0
        || hunk_bytes <= 0
        || unit_bytes <= 0
        || hunk_bytes % unit_bytes != 0
        || codec_count < 0
    {
        return Err(PyValueError::new_err("Invalid CHD map layout"));
    }
    if data.len() < 16 {
        return Err(PyValueError::new_err("Truncated CHD map header"));
    }
    if data[12] > 24
        || data[13] > 32
        || data[14] > 32
        || hunk_bytes > 0xff_ffff
        || hunk_count > i64::from(u32::MAX)
    {
        return Ok(None);
    }
    let payload_len = u32::from_be_bytes(data[..4].try_into().expect("map size")) as usize;
    if payload_len > data.len() - 16 || hunk_count as u64 > 1024 * payload_len as u64 {
        return Err(PyValueError::new_err("Corrupt CHD map"));
    }
    let columns = py.detach(|| {
        crate::map::columns(
            data,
            hunk_count as usize,
            hunk_bytes as u64,
            (hunk_bytes / unit_bytes) as u64,
            codec_count as u64,
        )
    })?;
    let Some((types, lengths, offsets, crcs)) = columns else {
        return Ok(None);
    };
    Ok(Some((
        PyBytes::new(py, &types),
        PyBytes::new(py, &lengths),
        PyBytes::new(py, &offsets),
        PyBytes::new(py, &crcs),
    )))
}

#[pyfunction]
pub(crate) fn encode_huff<'py>(py: Python<'py>, data: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    let encoded = py.detach(|| {
        let mut encoded = Vec::new();
        Huffman8BitEncoder::new()
            .encode(data, &mut encoded)
            .map_err(|_| PyValueError::new_err("Could not encode CHD Huffman data"))?;
        Ok::<_, PyErr>(encoded)
    })?;
    Ok(PyBytes::new(py, &encoded))
}

#[pyfunction]
pub(crate) fn extract_frames<'py>(
    py: Python<'py>,
    data: &[u8],
    frame_size: isize,
    offset: isize,
    size: isize,
) -> PyResult<Bound<'py, PyBytes>> {
    if frame_size <= 0
        || offset < 0
        || size < 0
        || offset > frame_size
        || size > frame_size - offset
    {
        return Err(PyValueError::new_err("Invalid frame layout"));
    }
    let frame_size = frame_size as usize;
    if !data.len().is_multiple_of(frame_size) {
        return Err(PyValueError::new_err("Data does not contain whole frames"));
    }
    let offset = offset as usize;
    let size = size as usize;
    let output = py.detach(|| {
        let mut output = Vec::with_capacity(data.len() / frame_size * size);
        for frame in data.chunks_exact(frame_size) {
            output.extend_from_slice(&frame[offset..offset + size]);
        }
        output
    });
    Ok(PyBytes::new(py, &output))
}

const SYNC: [u8; 12] = [0, 255, 255, 255, 255, 255, 255, 255, 255, 255, 255, 0];
const SECTOR_SIZE: usize = 2352;
const P_OFFSET: usize = 0x81c;
const Q_OFFSET: usize = 0x8c8;

const fn forward(value: u8) -> u8 {
    (value << 1) ^ if value & 0x80 == 0 { 0 } else { 0x1d }
}

const BACKWARD: [u8; 256] = {
    let mut table = [0; 256];
    let mut i = 0;
    while i < table.len() {
        let value = i as u8;
        table[(value ^ forward(value)) as usize] = value;
        i += 1;
    }
    table
};

// Check the ECMA-130 Annex A parity columns directly. Mode 2 omits the address header.
fn parity_matches(
    sector: &[u8],
    parity_start: usize,
    major: usize,
    minor: usize,
    stride: usize,
    step: usize,
) -> bool {
    let size = major * minor;
    let mode_two = sector[0xf] == 2;
    for column in 0..major {
        let mut index = (column / 2) * stride + (column & 1);
        let mut a = 0;
        let mut b = 0;
        for _ in 0..minor {
            let value = if mode_two && index < 4 {
                0
            } else {
                sector[0xc + index]
            };
            a = forward(a ^ value);
            b ^= value;
            index += step;
            if index >= size {
                index -= size;
            }
        }
        let first = BACKWARD[(forward(a) ^ b) as usize];
        if sector[parity_start + column] != first
            || sector[parity_start + column + major] != first ^ b
        {
            return false;
        }
    }
    true
}

#[pyfunction]
pub(crate) fn strip_cd_ecc<'py>(
    py: Python<'py>,
    data: &[u8],
) -> PyResult<(Bound<'py, PyBytes>, Bound<'py, PyBytes>)> {
    if !data.len().is_multiple_of(SECTOR_SIZE) {
        return Err(PyValueError::new_err(
            "Data does not consist of whole 2352-byte CD sectors",
        ));
    }
    let (data, bitmap) = py.detach(|| {
        let mut data = data.to_vec();
        let mut bitmap = vec![0; (data.len() / SECTOR_SIZE).div_ceil(8)];
        for (index, sector) in data.as_chunks_mut::<SECTOR_SIZE>().0.iter_mut().enumerate() {
            if sector[..0xc] == SYNC
                && matches!(sector[0xf], 1 | 2)
                && parity_matches(sector, P_OFFSET, 86, 24, 2, 86)
                && parity_matches(sector, Q_OFFSET, 52, 43, 86, 88)
            {
                bitmap[index / 8] |= 1 << (index % 8);
                sector[..0xc].fill(0);
                sector[P_OFFSET..].fill(0);
            }
        }
        (data, bitmap)
    });
    Ok((PyBytes::new(py, &data), PyBytes::new(py, &bitmap)))
}
