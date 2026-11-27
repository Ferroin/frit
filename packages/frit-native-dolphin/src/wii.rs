// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

use std::borrow::Cow;

use pyo3::prelude::*;
use pyo3::types::PyBytes;

use crate::decode;
use crate::fritcrypto::{self, Aes};

const SECTOR: usize = 0x8000;
const HEADER: usize = 0x400;
const PAYLOAD: usize = SECTOR - HEADER;
const SECTORS: usize = 64;
const H0_COUNT: usize = 31;
const DIGEST: usize = 20;
const HASHES_PER_TABLE: usize = 8;
const H0_BYTES: usize = H0_COUNT * DIGEST;
const TABLE_BYTES: usize = HASHES_PER_TABLE * DIGEST;
const H1_OFFSET: usize = 0x0280;
const H2_OFFSET: usize = 0x0340;
const IV_OFFSET: usize = 0x03d0;
const EXCEPTION: usize = 2 + DIGEST;

struct HashGroup {
    h0: Vec<u8>,
    h1: [u8; SECTORS * DIGEST],
    h2: [u8; TABLE_BYTES],
}

impl HashGroup {
    fn new(payload: &[u8]) -> Self {
        let mut h0 = vec![0; SECTORS * H0_BYTES];
        let mut h1 = [0; SECTORS * DIGEST];
        let mut h2 = [0; TABLE_BYTES];
        let (present, missing) = h0.split_at_mut(payload.len() / HEADER * DIGEST);
        fritcrypto::sha1_many(payload, HEADER, present);
        if !missing.is_empty() {
            let zero_digest = fritcrypto::sha1(&[0; HEADER]);
            for digest in missing.as_chunks_mut::<DIGEST>().0 {
                digest.copy_from_slice(&zero_digest);
            }
        }
        fritcrypto::sha1_many(&h0, H0_BYTES, &mut h1);
        fritcrypto::sha1_many(&h1, TABLE_BYTES, &mut h2);
        Self { h0, h1, h2 }
    }

    fn tables(&self, sector: usize) -> [(usize, &[u8]); 3] {
        let h0 = sector * H0_BYTES;
        let h1 = (sector / HASHES_PER_TABLE) * TABLE_BYTES;
        [
            (0, &self.h0[h0..h0 + H0_BYTES]),
            (H1_OFFSET, &self.h1[h1..h1 + TABLE_BYTES]),
            (H2_OFFSET, &self.h2),
        ]
    }
}

fn key<'a>(key: &'a [u8], message: &'static str) -> PyResult<&'a [u8; 16]> {
    key.try_into().map_err(|_| decode(message))
}

fn sector_count(data: &[u8], message: &'static str) -> PyResult<usize> {
    if !data.len().is_multiple_of(SECTOR) {
        return Err(decode(message));
    }
    Ok(data.len() / SECTOR)
}

fn wii_iv(sector: &[u8]) -> &[u8; 16] {
    sector[IV_OFFSET..IV_OFFSET + 16].try_into().unwrap()
}

fn offset(record: &[u8]) -> usize {
    usize::from(u16::from_be_bytes([record[0], record[1]]))
}

fn reconstruct(
    key: &[u8; 16],
    payload: &[u8],
    exceptions: &[u8],
    output: &mut [u8],
) -> PyResult<()> {
    let sectors = output.len() / SECTOR;
    let required = sectors * PAYLOAD;
    let payload = if payload.len() >= required {
        Cow::Borrowed(&payload[..required])
    } else {
        let mut padded = Vec::with_capacity(required);
        padded.extend(payload);
        padded.resize(required, 0);
        Cow::Owned(padded)
    };

    let hashes = HashGroup::new(&payload);
    let mut headers = vec![0; sectors * HEADER];
    for (i, header) in headers.as_chunks_mut::<HEADER>().0.iter_mut().enumerate() {
        for (offset, table) in hashes.tables(i) {
            header[offset..offset + table.len()].copy_from_slice(table);
        }
    }
    for record in exceptions.as_chunks::<EXCEPTION>().0 {
        let offset = offset(record);
        headers[offset..offset + DIGEST].copy_from_slice(&record[2..]);
    }

    let aes = Aes::new(key, true);
    for ((sector, header), payload) in output
        .as_chunks_mut::<SECTOR>()
        .0
        .iter_mut()
        .zip(headers.as_chunks::<HEADER>().0.iter())
        .zip(payload.as_chunks::<PAYLOAD>().0.iter())
    {
        let (encrypted_header, encrypted_payload) = sector.split_at_mut(HEADER);
        aes.crypt(&[0; 16], header, encrypted_header)?;
        aes.crypt(wii_iv(encrypted_header), payload, encrypted_payload)?;
    }
    Ok(())
}

/// Reconstruct a Wii hash group with packed 2-byte offset and 20-byte exception records.
#[pyfunction]
pub fn reconstruct_wii_sectors<'py>(
    py: Python<'py>,
    key: &Bound<'py, PyBytes>,
    payload: &Bound<'py, PyBytes>,
    exceptions: &Bound<'py, PyBytes>,
    sectors: i32,
) -> PyResult<Bound<'py, PyBytes>> {
    let key = self::key(key.as_bytes(), "Invalid Wii partition key length")?;
    let sectors = usize::try_from(sectors)
        .ok()
        .filter(|&count| count <= SECTORS)
        .ok_or_else(|| decode("Invalid Wii hash group sector count"))?;
    let exceptions = exceptions.as_bytes();
    if exceptions.len() % EXCEPTION != 0 {
        return Err(decode("Truncated Wii hash exception record"));
    }
    for record in exceptions.as_chunks::<EXCEPTION>().0 {
        let position = offset(record);
        if position / HEADER >= sectors || position % HEADER > HEADER - DIGEST {
            return Err(decode("Wii hash exception lies outside a sector header"));
        }
    }
    let payload = payload.as_bytes();
    PyBytes::new_with(py, sectors * SECTOR, |output| {
        if output.is_empty() {
            return Ok(());
        }
        py.detach(|| reconstruct(key, payload, exceptions, output))
    })
}

fn deconstruct(key: &[u8; 16], data: &[u8], payload: &mut [u8]) -> PyResult<Vec<u8>> {
    let mut headers = vec![0; data.len() / SECTOR * HEADER];
    let aes = Aes::new(key, false);
    for ((sector, header), payload) in data
        .as_chunks::<SECTOR>()
        .0
        .iter()
        .zip(headers.as_chunks_mut::<HEADER>().0.iter_mut())
        .zip(payload.as_chunks_mut::<PAYLOAD>().0.iter_mut())
    {
        aes.crypt(&[0; 16], &sector[..HEADER], header)?;
        aes.crypt(wii_iv(sector), &sector[HEADER..], payload)?;
    }
    let hashes = HashGroup::new(payload);
    let mut exceptions = Vec::new();
    for (i, header) in headers.as_chunks::<HEADER>().0.iter().enumerate() {
        for (offset, table) in hashes.tables(i) {
            let actual = &header[offset..offset + table.len()];
            for (j, (actual, canonical)) in actual
                .as_chunks::<DIGEST>()
                .0
                .iter()
                .zip(table.as_chunks::<DIGEST>().0.iter())
                .enumerate()
            {
                if actual != canonical {
                    let position = (i * HEADER + offset + j * DIGEST) as u16;
                    exceptions.extend(position.to_be_bytes());
                    exceptions.extend(actual);
                }
            }
        }
    }
    Ok(exceptions)
}

/// Decrypt a Wii hash group and return `(decrypted_payload, packed_exceptions)`.
#[pyfunction]
pub fn deconstruct_wii_sectors<'py>(
    py: Python<'py>,
    key: &Bound<'py, PyBytes>,
    data: &Bound<'py, PyBytes>,
) -> PyResult<(Bound<'py, PyBytes>, Bound<'py, PyBytes>)> {
    let key = self::key(key.as_bytes(), "Invalid Wii partition key length")?;
    let data = data.as_bytes();
    let sectors = sector_count(data, "Wii sector data is not a whole number of sectors")?;
    if sectors > SECTORS {
        return Err(decode("Invalid Wii hash group sector count"));
    }
    let mut exceptions = Vec::new();
    let payload = PyBytes::new_with(py, sectors * PAYLOAD, |output| {
        if !output.is_empty() {
            exceptions = py.detach(|| deconstruct(key, data, output))?;
        }
        Ok(())
    })?;
    Ok((payload, PyBytes::new(py, &exceptions)))
}

/// Decrypt the payloads of consecutive Wii sectors using the IVs in their hash headers.
#[pyfunction]
pub fn decrypt_wii_sectors<'py>(
    py: Python<'py>,
    key: &Bound<'py, PyBytes>,
    data: &Bound<'py, PyBytes>,
) -> PyResult<Bound<'py, PyBytes>> {
    let key = self::key(key.as_bytes(), "Invalid Wii partition key length")?;
    let data = data.as_bytes();
    let sectors = sector_count(data, "Wii sector data is not a whole number of sectors")?;
    PyBytes::new_with(py, sectors * PAYLOAD, |output| {
        py.detach(|| {
            let aes = Aes::new(key, false);
            for (sector, payload) in data
                .as_chunks::<SECTOR>()
                .0
                .iter()
                .zip(output.as_chunks_mut::<PAYLOAD>().0.iter_mut())
            {
                aes.crypt(wii_iv(sector), &sector[HEADER..], payload)?;
            }
            Ok(())
        })
    })
}

/// Decrypt consecutive NFS blocks using their big-endian disc indices as IVs.
#[pyfunction]
pub fn decrypt_nfs_blocks<'py>(
    py: Python<'py>,
    key: &Bound<'py, PyBytes>,
    data: &Bound<'py, PyBytes>,
    first_block: u64,
) -> PyResult<Bound<'py, PyBytes>> {
    let key = self::key(key.as_bytes(), "Invalid NFS key length")?;
    let data = data.as_bytes();
    sector_count(data, "NFS data is not a whole number of blocks")?;
    PyBytes::new_with(py, data.len(), |output| {
        py.detach(|| {
            let aes = Aes::new(key, false);
            let mut iv = [0; 16];
            for (index, (input, output)) in data
                .as_chunks::<SECTOR>()
                .0
                .iter()
                .zip(output.as_chunks_mut::<SECTOR>().0.iter_mut())
                .enumerate()
            {
                iv[8..].copy_from_slice(&first_block.wrapping_add(index as u64).to_be_bytes());
                aes.crypt(&iv, input, output)?;
            }
            Ok(())
        })
    })
}
