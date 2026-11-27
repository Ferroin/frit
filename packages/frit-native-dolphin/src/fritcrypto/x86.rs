// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: MITNFA

#[cfg(target_arch = "x86")]
use std::arch::x86::*;
#[cfg(target_arch = "x86_64")]
use std::arch::x86_64::*;

mod lanes;
pub use lanes::{sha1_avx, sha1_avx2};

#[target_feature(enable = "aes,sse2")]
pub unsafe fn encrypt(keys: &[[u32; 4]; 11], iv: &[u8; 16], input: &[u8], output: &mut [u8]) {
    // SAFETY: all loads and stores use unaligned intrinsics on 16-byte arrays.
    unsafe {
        let keys = keys
            .each_ref()
            .map(|key| _mm_loadu_si128(key.as_ptr().cast()));
        let mut state = _mm_loadu_si128(iv.as_ptr().cast());
        for (input, output) in input
            .as_chunks::<16>()
            .0
            .iter()
            .zip(output.as_chunks_mut::<16>().0)
        {
            state = _mm_xor_si128(
                state,
                _mm_xor_si128(_mm_loadu_si128(input.as_ptr().cast()), keys[0]),
            );
            for key in &keys[1..10] {
                state = _mm_aesenc_si128(state, *key);
            }
            state = _mm_aesenclast_si128(state, keys[10]);
            _mm_storeu_si128(output.as_mut_ptr().cast(), state);
        }
    }
}

#[target_feature(enable = "aes,sse2")]
pub unsafe fn decrypt(keys: &[[u32; 4]; 11], iv: &[u8; 16], input: &[u8], output: &mut [u8]) {
    const PARALLEL: usize = 8;
    // SAFETY: all loads and stores use unaligned intrinsics on 16-byte arrays.
    unsafe {
        let keys = keys
            .each_ref()
            .map(|key| _mm_loadu_si128(key.as_ptr().cast()));
        let mut previous = _mm_loadu_si128(iv.as_ptr().cast());
        let (batches, tail) = input.as_chunks::<{ 16 * PARALLEL }>();
        let (out_batches, out_tail) = output.as_chunks_mut::<{ 16 * PARALLEL }>();
        for (batch, out) in batches.iter().zip(out_batches) {
            let cipher: [__m128i; PARALLEL] =
                std::array::from_fn(|j| _mm_loadu_si128(batch.as_ptr().add(16 * j).cast()));
            let mut states = cipher.map(|block| _mm_xor_si128(block, keys[0]));
            for key in &keys[1..10] {
                for block in &mut states {
                    *block = _mm_aesdec_si128(*block, *key);
                }
            }
            for (j, block) in states.into_iter().enumerate() {
                let result = _mm_xor_si128(_mm_aesdeclast_si128(block, keys[10]), previous);
                _mm_storeu_si128(out.as_mut_ptr().add(16 * j).cast(), result);
                previous = cipher[j];
            }
        }
        for (input, output) in tail
            .as_chunks::<16>()
            .0
            .iter()
            .zip(out_tail.as_chunks_mut::<16>().0)
        {
            let cipher = _mm_loadu_si128(input.as_ptr().cast());
            let mut state = _mm_xor_si128(cipher, keys[0]);
            for key in &keys[1..10] {
                state = _mm_aesdec_si128(state, *key);
            }
            _mm_storeu_si128(
                output.as_mut_ptr().cast(),
                _mm_xor_si128(_mm_aesdeclast_si128(state, keys[10]), previous),
            );
            previous = cipher;
        }
    }
}

#[target_feature(enable = "sha,ssse3,sse4.1")]
pub unsafe fn sha1_blocks(state: &mut [u32; 5], data: &[u8]) {
    // SAFETY: loads and stores are unaligned and use the first 16 bytes of the state or a 16-byte part of a block.
    unsafe {
        let reverse = _mm_set_epi8(0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15);
        let mut abcd = _mm_shuffle_epi32::<0x1b>(_mm_loadu_si128(state.as_ptr().cast()));
        let mut e0 = _mm_set_epi32(state[4] as i32, 0, 0, 0);

        macro_rules! step {
            ($e_in:ident, $e_out:ident, $m0:ident, $m1:ident, $m2:ident, $m3:ident, $op:literal) => {
                $e_in = _mm_sha1nexte_epu32($e_in, $m0);
                $e_out = abcd;
                $m1 = _mm_sha1msg2_epu32($m1, $m0);
                abcd = _mm_sha1rnds4_epu32::<$op>(abcd, $e_in);
                $m3 = _mm_sha1msg1_epu32($m3, $m0);
                $m2 = _mm_xor_si128($m2, $m0);
            };
        }

        for block in data.as_chunks::<64>().0 {
            let (saved_abcd, saved_e) = (abcd, e0);
            let [mut m0, mut m1, mut m2, mut m3] = std::array::from_fn(|i| {
                _mm_shuffle_epi8(_mm_loadu_si128(block.as_ptr().add(16 * i).cast()), reverse)
            });
            e0 = _mm_add_epi32(e0, m0);
            let mut e1 = abcd;
            abcd = _mm_sha1rnds4_epu32::<0>(abcd, e0);
            e1 = _mm_sha1nexte_epu32(e1, m1);
            e0 = abcd;
            abcd = _mm_sha1rnds4_epu32::<0>(abcd, e1);
            m0 = _mm_sha1msg1_epu32(m0, m1);
            e0 = _mm_sha1nexte_epu32(e0, m2);
            e1 = abcd;
            abcd = _mm_sha1rnds4_epu32::<0>(abcd, e0);
            m1 = _mm_sha1msg1_epu32(m1, m2);
            m0 = _mm_xor_si128(m0, m2);
            e1 = _mm_sha1nexte_epu32(e1, m3);
            e0 = abcd;
            m0 = _mm_sha1msg2_epu32(m0, m3);
            abcd = _mm_sha1rnds4_epu32::<0>(abcd, e1);
            m2 = _mm_sha1msg1_epu32(m2, m3);
            m1 = _mm_xor_si128(m1, m3);

            step!(e0, e1, m0, m1, m2, m3, 0);
            step!(e1, e0, m1, m2, m3, m0, 1);
            step!(e0, e1, m2, m3, m0, m1, 1);
            step!(e1, e0, m3, m0, m1, m2, 1);
            step!(e0, e1, m0, m1, m2, m3, 1);
            step!(e1, e0, m1, m2, m3, m0, 1);
            step!(e0, e1, m2, m3, m0, m1, 2);
            step!(e1, e0, m3, m0, m1, m2, 2);
            step!(e0, e1, m0, m1, m2, m3, 2);
            step!(e1, e0, m1, m2, m3, m0, 2);
            step!(e0, e1, m2, m3, m0, m1, 2);
            step!(e1, e0, m3, m0, m1, m2, 3);
            step!(e0, e1, m0, m1, m2, m3, 3);
            // Finish the schedule for the last two sets of four rounds.
            e1 = _mm_sha1nexte_epu32(e1, m1);
            e0 = abcd;
            m2 = _mm_sha1msg2_epu32(m2, m1);
            abcd = _mm_sha1rnds4_epu32::<3>(abcd, e1);
            m3 = _mm_xor_si128(m3, m1);
            e0 = _mm_sha1nexte_epu32(e0, m2);
            e1 = abcd;
            m3 = _mm_sha1msg2_epu32(m3, m2);
            abcd = _mm_sha1rnds4_epu32::<3>(abcd, e0);
            e1 = _mm_sha1nexte_epu32(e1, m3);
            e0 = _mm_sha1nexte_epu32(abcd, saved_e);
            abcd = _mm_add_epi32(_mm_sha1rnds4_epu32::<3>(abcd, e1), saved_abcd);
        }
        _mm_storeu_si128(state.as_mut_ptr().cast(), _mm_shuffle_epi32::<0x1b>(abcd));
        state[4] = _mm_extract_epi32::<3>(e0) as u32;
    }
}
