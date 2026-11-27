// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

use pyo3::exceptions::PyMemoryError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

use crate::{be32, decode, signed_size};

const STATE_WORDS: usize = 521;
const SEED_WORDS: usize = 17;
const SEED_BYTES: usize = SEED_WORDS * 4;
const LAG: usize = 32;
const RESTART: usize = 0x8000;
const JUNK_FLAG: u32 = 1 << 31;

fn advance(state: &mut [u32; STATE_WORDS]) {
    for i in 0..LAG {
        state[i] ^= state[i + STATE_WORDS - LAG];
    }
    for i in LAG..STATE_WORDS {
        state[i] ^= state[i - LAG];
    }
}

fn sequence_word(state: &[u32; STATE_WORDS], index: usize) -> u32 {
    (state[index - 17] << 23) ^ (state[index - 16] >> 9) ^ state[index - 1]
}

fn encode_word(value: u32) -> [u8; 4] {
    ((value & 0xff00_ffff) | ((value >> 2) & 0x00ff_0000)).to_be_bytes()
}

fn junk(seed: &[u8], output: &mut [u8], skip: usize) {
    let mut state = [0; STATE_WORDS];
    for (word, bytes) in state.iter_mut().zip(seed.as_chunks::<4>().0.iter()) {
        *word = be32(bytes);
    }
    for i in SEED_WORDS..STATE_WORDS {
        state[i] = sequence_word(&state, i);
    }
    for _ in 0..4 + skip / (STATE_WORDS * 4) {
        advance(&mut state);
    }

    let mut word = (skip / 4) % STATE_WORDS;
    let mut output = output;
    let byte = skip % 4;
    if byte != 0 {
        let count = output.len().min(4 - byte);
        let (head, rest) = output.split_at_mut(count);
        head.copy_from_slice(&encode_word(state[word])[byte..byte + count]);
        output = rest;
        word += 1;
    }

    let (mut blocks, tail) = output.as_chunks_mut::<4>();
    while !blocks.is_empty() {
        if word == STATE_WORDS {
            advance(&mut state);
            word = 0;
        }
        let count = blocks.len().min(STATE_WORDS - word);
        let (head, rest) = blocks.split_at_mut(count);
        for (target, &value) in head.iter_mut().zip(&state[word..word + count]) {
            *target = encode_word(value);
        }
        word += count;
        blocks = rest;
    }
    if !tail.is_empty() {
        if word == STATE_WORDS {
            advance(&mut state);
            word = 0;
        }
        tail.copy_from_slice(&encode_word(state[word])[..tail.len()]);
    }
}

fn records(
    mut data: &[u8],
    expected: usize,
    mut record: impl FnMut(usize, usize, bool, &[u8]),
) -> PyResult<()> {
    let mut written = 0;
    while !data.is_empty() {
        let (header, rest) = data
            .split_first_chunk::<4>()
            .ok_or_else(|| decode("Truncated RVZ packed chunk header"))?;
        let header = u32::from_be_bytes(*header);
        let is_junk = header & JUNK_FLAG != 0;
        let size = (header & !JUNK_FLAG) as usize;
        let stored = if is_junk { SEED_BYTES } else { size };
        let (bytes, rest) = rest.split_at_checked(stored).ok_or_else(|| {
            decode(if is_junk {
                "Truncated RVZ LFG seed"
            } else {
                "Truncated RVZ literal chunk"
            })
        })?;
        if size > expected - written {
            break;
        }
        record(written, size, is_junk, bytes);
        written += size;
        data = rest;
    }
    if data.is_empty() && written == expected {
        return Ok(());
    }
    Err(decode(
        "RVZ packed data does not match its expected decoded size",
    ))
}

/// Decode one packed RVZ group of the given decoded size.
#[pyfunction]
pub fn unpack_rvz<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyBytes>,
    data_offset: &Bound<'py, PyAny>,
    expected_size: isize,
) -> PyResult<Bound<'py, PyBytes>> {
    let data = data.as_bytes();
    let offset = data_offset.rem(RESTART)?.extract::<usize>()?;
    let expected = signed_size(expected_size, "Invalid RVZ decoded size")?;
    py.detach(|| records(data, expected, |_, _, _, _| {}))?;
    PyBytes::new_with(py, expected, |output| {
        py.detach(|| {
            records(data, expected, |written, size, is_junk, bytes| {
                let target = &mut output[written..written + size];
                if is_junk {
                    if !target.is_empty() {
                        junk(bytes, target, (offset + written % RESTART) % RESTART);
                    }
                } else {
                    target.copy_from_slice(bytes);
                }
            })
        })
    })
}

fn recover_seed(block: &[u8]) -> Option<[u8; SEED_BYTES]> {
    let mut state = [0; STATE_WORDS];
    for (word, bytes) in state.iter_mut().zip(block.as_chunks::<4>().0.iter()) {
        if bytes[0] & 3 != bytes[1] >> 6 {
            return None;
        }
        *word = (u32::from(bytes[0]) << 24)
            | (u32::from(bytes[1] & 0x3f) << 18)
            | (be32(bytes) & 0xffff);
    }
    for _ in 0..4 {
        for i in (LAG..STATE_WORDS).rev() {
            state[i] ^= state[i - LAG];
        }
        for i in (0..LAG).rev() {
            state[i] ^= state[i + STATE_WORDS - LAG];
        }
    }
    for i in SEED_WORDS..STATE_WORDS {
        if (state[i] ^ sequence_word(&state, i)) & 0xfffc_fe7f != 0 {
            return None;
        }
    }
    state[0] &= 0xfffc_ffff;
    for k in 1..SEED_WORDS {
        let i = k + 16;
        let bits = (state[i] ^ (state[i - 17] << 23) ^ state[i - 1]) & 0x0180;
        state[k] = (state[k] & 0xfffc_ffff) | (bits << 9);
    }
    let mut seed = [0; SEED_BYTES];
    for (bytes, word) in seed.as_chunks_mut::<4>().0.iter_mut().zip(state) {
        bytes.copy_from_slice(&word.to_be_bytes());
    }
    Some(seed)
}

fn append_literal(output: &mut Vec<u8>, data: &[u8]) {
    for literal in data.chunks((JUNK_FLAG - 1) as usize) {
        output.extend((literal.len() as u32).to_be_bytes());
        output.extend(literal);
    }
}

fn pack(data: &[u8], offset: usize) -> PyResult<Option<Vec<u8>>> {
    let mut output = Vec::new();
    let mut check = Vec::new();
    let mut pos = (RESTART - offset % RESTART) % RESTART;
    let mut literal_start = 0;
    while pos < data.len() {
        let size = RESTART.min(data.len() - pos);
        if size < 4 * STATE_WORDS {
            break;
        }
        let block = &data[pos..pos + size];
        if let Some(seed) = recover_seed(block) {
            if check.is_empty() {
                check
                    .try_reserve_exact(RESTART)
                    .map_err(|_| PyMemoryError::new_err(()))?;
                check.resize(RESTART, 0);
            }
            let check = &mut check[..size];
            junk(&seed, check, 0);
            if check != block {
                pos += size;
                continue;
            }
            if output.is_empty() {
                output
                    .try_reserve_exact(data.len())
                    .map_err(|_| PyMemoryError::new_err(()))?;
            }
            append_literal(&mut output, &data[literal_start..pos]);
            output.extend((JUNK_FLAG | size as u32).to_be_bytes());
            output.extend(seed);
            literal_start = pos + size;
        }
        pos += size;
    }
    if output.is_empty() {
        return Ok(None);
    }
    append_literal(&mut output, &data[literal_start..]);
    Ok(Some(output))
}

/// Pack a group using RVZ junk detection, or return `None` if it contains no recognizable junk blocks.
#[pyfunction]
pub fn pack_rvz<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyBytes>,
    data_offset: &Bound<'py, PyAny>,
) -> PyResult<Option<Bound<'py, PyBytes>>> {
    let offset = data_offset.rem(RESTART)?.extract::<usize>()?;
    let data = data.as_bytes();
    py.detach(|| pack(data, offset))
        .map(|result| result.map(|data| PyBytes::new(py, &data)))
}
