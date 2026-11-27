// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: MITNFA

//! Rust port of the shared fritcrypto implementation for public disc keys.

use std::sync::OnceLock;

use pyo3::PyResult;

use crate::crypto_error;

#[cfg(all(target_arch = "aarch64", target_endian = "little"))]
mod arm;
mod generic;
#[cfg(any(
    target_arch = "x86",
    target_arch = "x86_64",
    all(target_arch = "aarch64", target_endian = "little")
))]
mod lanes;
#[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
mod x86;

type ShaBlocks = unsafe fn(&mut [u32; 5], &[u8]);
type ShaMany = fn(&[u8], usize, &mut [u8]);
type AesCbc = unsafe fn(&[[u32; 4]; 11], &[u8; 16], &[u8], &mut [u8]);

struct Backend {
    names: [&'static str; 3],
    sha1: ShaBlocks,
    sha1_many: Option<ShaMany>,
    aes: [AesCbc; 2],
}

fn backend() -> &'static Backend {
    static BACKEND: OnceLock<Backend> = OnceLock::new();
    BACKEND.get_or_init(|| {
        #[allow(
            unused_mut,
            reason = "Accelerated architectures refine the portable backend"
        )]
        let mut backend = Backend {
            names: ["generic"; 3],
            sha1: generic::sha1_blocks,
            sha1_many: None,
            aes: [generic::cbc::<false>, generic::cbc::<true>],
        };
        #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
        {
            let disabled = std::env::var("FRIT_NATIVE_CRYPTO_DISABLE").unwrap_or_default();
            let enabled = |name| !disabled.split(',').any(|item| item == name);
            if enabled("shani")
                && std::is_x86_feature_detected!("sha")
                && std::is_x86_feature_detected!("sse4.1")
                && std::is_x86_feature_detected!("ssse3")
            {
                backend.sha1 = x86::sha1_blocks;
                backend.names[..2].fill("shani");
            }
            if enabled("aesni")
                && std::is_x86_feature_detected!("aes")
                && std::is_x86_feature_detected!("sse2")
            {
                backend.aes = [x86::decrypt, x86::encrypt];
                backend.names[2] = "aesni";
            }
            if enabled("avx2") && std::is_x86_feature_detected!("avx2") {
                backend.sha1_many =
                    Some(|data, size, out| sha1_lanes(data, size, out, x86::sha1_avx2));
                backend.names[1] = "avx2";
            } else if backend.names[1] == "generic"
                && enabled("avx")
                && std::is_x86_feature_detected!("avx")
                && std::is_x86_feature_detected!("ssse3")
            {
                backend.sha1_many =
                    Some(|data, size, out| sha1_lanes(data, size, out, x86::sha1_avx));
                backend.names[1] = "avx";
            }
        }

        #[cfg(all(target_arch = "aarch64", target_endian = "little"))]
        {
            let disabled = std::env::var("FRIT_NATIVE_CRYPTO_DISABLE").unwrap_or_default();
            let enabled = |name| !disabled.split(',').any(|item| item == name);
            if enabled("armv8-sha1") && std::arch::is_aarch64_feature_detected!("sha2") {
                backend.sha1 = arm::sha1_blocks;
                backend.names[..2].fill("armv8-sha1");
            } else if enabled("neon") && std::arch::is_aarch64_feature_detected!("neon") {
                backend.sha1_many =
                    Some(|data, size, out| sha1_lanes(data, size, out, arm::sha1_neon));
                backend.names[1] = "neon";
            }
            if enabled("armv8-aes") && std::arch::is_aarch64_feature_detected!("aes") {
                backend.aes = [arm::decrypt, arm::encrypt];
                backend.names[2] = "armv8-aes";
            }
        }
        backend
    })
}

pub fn implementations() -> [&'static str; 3] {
    backend().names
}

const SHA_INITIAL: [u32; 5] = [
    0x6745_2301,
    0xefcd_ab89,
    0x98ba_dcfe,
    0x1032_5476,
    0xc3d2_e1f0,
];

fn sha1_tail(rest: &[u8], size: usize, tail: &mut [u8; 128]) -> usize {
    let end = if rest.len() < 56 { 64 } else { 128 };
    tail[..rest.len()].copy_from_slice(rest);
    tail[rest.len()] = 0x80;
    tail[end - 8..end].copy_from_slice(&(size as u64).wrapping_mul(8).to_be_bytes());
    end
}

fn write_digest(state: [u32; 5], digest: &mut [u8]) {
    for (word, bytes) in state
        .into_iter()
        .zip(digest.as_chunks_mut::<4>().0.iter_mut())
    {
        bytes.copy_from_slice(&word.to_be_bytes());
    }
}

pub fn sha1(data: &[u8]) -> [u8; 20] {
    let blocks = backend().sha1;
    let mut state = SHA_INITIAL;
    let mut tail = [0; 128];
    let (whole, rest) = data.split_at(data.len() / 64 * 64);
    let end = sha1_tail(rest, data.len(), &mut tail);
    // SAFETY: dispatch checks the required CPU features. Both inputs hold whole 64-byte blocks.
    unsafe {
        blocks(&mut state, whole);
        blocks(&mut state, &tail[..end]);
    }
    let mut digest = [0; 20];
    write_digest(state, &mut digest);
    digest
}

fn sha1_each(data: &[u8], size: usize, digests: &mut [u8]) {
    for (message, digest) in data
        .chunks_exact(size)
        .zip(digests.as_chunks_mut::<20>().0.iter_mut())
    {
        digest.copy_from_slice(&sha1(message));
    }
}

pub fn sha1_many(data: &[u8], size: usize, digests: &mut [u8]) {
    backend().sha1_many.unwrap_or(sha1_each)(data, size, digests);
}

#[cfg(any(
    target_arch = "x86",
    target_arch = "x86_64",
    all(target_arch = "aarch64", target_endian = "little")
))]
type ShaLanes<const LANES: usize> = unsafe fn(&mut [[u32; 5]; LANES], [&[u8]; LANES], usize);

#[cfg(any(
    target_arch = "x86",
    target_arch = "x86_64",
    all(target_arch = "aarch64", target_endian = "little")
))]
fn sha1_lanes<const LANES: usize>(
    data: &[u8],
    size: usize,
    digests: &mut [u8],
    blocks: ShaLanes<LANES>,
) {
    let whole = size / 64 * 64;
    let mut batch_out = digests.chunks_exact_mut(LANES * 20);
    let mut batches = data.chunks_exact(LANES * size);
    for (batch, output) in batches.by_ref().zip(batch_out.by_ref()) {
        let mut states = [SHA_INITIAL; LANES];
        let mut tails = [[0; 128]; LANES];
        let messages = std::array::from_fn(|lane| &batch[lane * size..(lane + 1) * size]);
        let mut end = 0;
        for (message, tail) in messages.iter().zip(&mut tails) {
            end = sha1_tail(&message[whole..], size, tail);
        }
        // SAFETY: the caller selects this routine only when the CPU supports the chosen vector instructions.
        // Each lane has at least `whole` bytes of message data and exactly `end` bytes of padded tail.
        unsafe {
            blocks(&mut states, messages, whole);
            blocks(&mut states, tails.each_ref().map(|tail| &tail[..end]), end);
        }
        for (state, digest) in states
            .into_iter()
            .zip(output.as_chunks_mut::<20>().0.iter_mut())
        {
            write_digest(state, digest);
        }
    }
    sha1_each(batches.remainder(), size, batch_out.into_remainder());
}

pub struct Aes {
    keys: [[u32; 4]; 11],
    crypt: AesCbc,
}

impl Aes {
    pub fn new(key: &[u8; 16], encrypt: bool) -> Self {
        Self {
            keys: generic::expand(key, encrypt),
            crypt: backend().aes[usize::from(encrypt)],
        }
    }

    pub fn crypt(&self, iv: &[u8; 16], input: &[u8], out: &mut [u8]) -> PyResult<()> {
        if input.len() != out.len() || !input.len().is_multiple_of(16) {
            return Err(crypto_error("Invalid fritcrypto AES-CBC buffer size"));
        }
        // SAFETY: dispatch checks CPU features and the two buffers contain equal numbers of whole blocks.
        unsafe { (self.crypt)(&self.keys, iv, input, out) };
        Ok(())
    }
}
