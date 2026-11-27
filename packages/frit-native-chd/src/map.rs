// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later AND BSD-3-Clause

//! Decoder for the compact V5 map columns exposed to FRIT's Python parser.

use crc::{CRC_16_IBM_3740, Crc};
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;

const MAP_CRC: Crc<u16> = Crc::<u16>::new(&CRC_16_IBM_3740);
const OFFSET_LIMIT: u64 = 1 << 48;

struct Bits<'a> {
    data: &'a [u8],
    position: usize,
}

impl Bits<'_> {
    fn peek(&self, count: u8) -> u64 {
        let start = self.position / 8;
        let mut value = 0;
        for index in 0..5 {
            value = (value << 8) | u64::from(*self.data.get(start + index).unwrap_or(&0));
        }
        (value >> (40 - self.position % 8 - usize::from(count))) & ((1 << count) - 1)
    }

    fn read(&mut self, count: u8) -> u64 {
        let value = self.peek(count);
        self.position += usize::from(count);
        value
    }
}

fn tree(bits: &mut Bits<'_>) -> PyResult<[(u8, u8); 256]> {
    let mut lengths = [0; 16];
    let mut index = 0;
    while index < lengths.len() {
        let mut value = bits.read(4);
        let mut count = 1;
        if value == 1 {
            value = bits.read(4);
            if value != 1 {
                count = bits.read(4) as usize + 3;
            }
        }
        let run = lengths
            .get_mut(index..index + count)
            .ok_or_else(|| PyValueError::new_err("Huffman tree run exceeds alphabet"))?;
        run.fill(value as u8);
        index += count;
    }
    let mut codes = [0_usize; 9];
    for &length in &lengths {
        let count = codes
            .get_mut(length as usize)
            .ok_or_else(|| PyValueError::new_err("Huffman code length exceeds maximum"))?;
        *count += 1;
    }
    let mut start = 0;
    for length in (1..=8).rev() {
        let total = start + codes[length];
        if length != 1 && !total.is_multiple_of(2) {
            return Err(PyValueError::new_err("Invalid Huffman tree"));
        }
        codes[length] = start;
        start = total / 2;
    }

    let mut table = [(0, 0); 256];
    for (symbol, length) in lengths
        .into_iter()
        .enumerate()
        .filter(|(_, length)| *length != 0)
    {
        let copies = 1 << (8 - length);
        let first = codes[length as usize] * copies;
        codes[length as usize] += 1;
        let entries = table
            .get_mut(first..first + copies)
            .ok_or_else(|| PyValueError::new_err("Invalid Huffman tree"))?;
        entries.fill((symbol as u8, length));
    }
    Ok(table)
}

fn symbol(bits: &mut Bits<'_>, table: &[(u8, u8); 256]) -> PyResult<u8> {
    let (value, length) = table[bits.peek(8) as usize];
    if length == 0 {
        return Err(PyValueError::new_err("Invalid Huffman code"));
    }
    bits.position += usize::from(length);
    Ok(value)
}

type MapColumns = (Vec<u8>, Vec<u8>, Vec<u8>, Vec<u8>);

fn column(count: usize, bytes: usize) -> PyResult<Vec<u8>> {
    let mut result = Vec::new();
    let size = count
        .checked_mul(bytes)
        .ok_or_else(|| PyMemoryError::new_err(()));
    result
        .try_reserve_exact(size?)
        .map_err(|_| PyMemoryError::new_err(()))?;
    Ok(result)
}

pub(crate) fn columns(
    data: &[u8],
    count: usize,
    hunk_bytes: u64,
    units: u64,
    codecs: u64,
) -> PyResult<Option<MapColumns>> {
    let mut bits = Bits {
        data: &data[16..],
        position: 0,
    };
    let table = tree(&mut bits)?;
    let mut kinds = column(count, 1)?;
    let mut last = 0;
    let mut repeat = 0;
    for _ in 0..count {
        if repeat != 0 {
            repeat -= 1;
        } else {
            match symbol(&mut bits, &table)? {
                7 => repeat = 2 + u16::from(symbol(&mut bits, &table)?),
                8 => {
                    repeat = 18
                        + (u16::from(symbol(&mut bits, &table)?) << 4)
                        + u16::from(symbol(&mut bits, &table)?)
                }
                value => last = value,
            }
        }
        kinds.push(last);
    }

    let mut digest = MAP_CRC.digest();
    let mut lengths = column(count, 4)?;
    let mut offsets = column(count, 8)?;
    let mut crcs = column(count, 2)?;
    let mut next_offset =
        u64::from_be_bytes([0, 0, data[4], data[5], data[6], data[7], data[8], data[9]]);
    let mut last_self = 0;
    let mut last_parent = 0;
    for (index, kind) in kinds.iter_mut().enumerate() {
        let (length, offset, crc) = match *kind {
            0..=4 => {
                let length = if *kind == 4 {
                    hunk_bytes
                } else {
                    bits.read(data[12])
                };
                let offset = next_offset;
                next_offset += length;
                (length, offset, bits.read(16) as u16)
            }
            5 | 9 | 10 => {
                match *kind {
                    5 => last_self = bits.read(data[13]),
                    10 => last_self += 1,
                    _ => {}
                }
                *kind = 5;
                (0, last_self, 0)
            }
            6 | 11..=13 => {
                match *kind {
                    6 => last_parent = bits.read(data[14]),
                    11 => last_parent = index as u64 * units,
                    13 => last_parent += units,
                    _ => {}
                }
                *kind = 6;
                (0, last_parent, 0)
            }
            code => {
                return Err(PyValueError::new_err(format!(
                    "Invalid CHD map entry type: {code}"
                )));
            }
        };
        if length >= 1 << 24 || offset >= OFFSET_LIMIT || next_offset >= OFFSET_LIMIT {
            return Ok(None);
        }
        if *kind < 4 && u64::from(*kind) >= codecs {
            return Err(PyValueError::new_err(
                "CHD map references an undefined codec",
            ));
        }
        let mut entry = [0; 12];
        entry[0] = *kind;
        entry[1..4].copy_from_slice(&length.to_be_bytes()[5..]);
        entry[4..10].copy_from_slice(&offset.to_be_bytes()[2..]);
        entry[10..].copy_from_slice(&crc.to_be_bytes());
        digest.update(&entry);
        lengths.extend_from_slice(&(length as u32).to_ne_bytes());
        offsets.extend_from_slice(&offset.to_ne_bytes());
        crcs.extend_from_slice(&crc.to_ne_bytes());
    }
    if bits.position.div_ceil(8) > bits.data.len()
        || digest.finalize() != u16::from_be_bytes([data[10], data[11]])
    {
        return Err(PyValueError::new_err("Corrupt CHD map"));
    }
    Ok(Some((kinds, lengths, offsets, crcs)))
}
