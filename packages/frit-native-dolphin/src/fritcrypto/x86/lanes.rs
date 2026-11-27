// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: MITNFA

use super::*;
use crate::fritcrypto::lanes::sha_lanes;

#[target_feature(enable = "avx2")]
unsafe fn load_avx2(data: [&[u8]; 8], offset: usize) -> [__m256i; 16] {
    let swap = _mm256_set_epi8(
        12, 13, 14, 15, 8, 9, 10, 11, 4, 5, 6, 7, 0, 1, 2, 3, 12, 13, 14, 15, 8, 9, 10, 11, 4, 5,
        6, 7, 0, 1, 2, 3,
    );
    let mut words = [_mm256_setzero_si256(); 16];
    for (half, target) in words.as_chunks_mut::<8>().0.iter_mut().enumerate() {
        // SAFETY: the caller supplies 64 available bytes at offset in each lane.
        let input = data.map(|lane| unsafe {
            _mm256_loadu_si256(lane.as_ptr().add(offset + 32 * half).cast())
        });
        let mut transposed = [_mm256_setzero_si256(); 8];
        for (row, out) in input
            .as_chunks::<4>()
            .0
            .iter()
            .zip(transposed.as_chunks_mut::<4>().0.iter_mut())
        {
            let t0 = _mm256_unpacklo_epi32(row[0], row[1]);
            let t1 = _mm256_unpackhi_epi32(row[0], row[1]);
            let t2 = _mm256_unpacklo_epi32(row[2], row[3]);
            let t3 = _mm256_unpackhi_epi32(row[2], row[3]);
            out[0] = _mm256_unpacklo_epi64(t0, t2);
            out[1] = _mm256_unpackhi_epi64(t0, t2);
            out[2] = _mm256_unpacklo_epi64(t1, t3);
            out[3] = _mm256_unpackhi_epi64(t1, t3);
        }
        for j in 0..4 {
            target[j] = _mm256_shuffle_epi8(
                _mm256_permute2x128_si256::<0x20>(transposed[j], transposed[j + 4]),
                swap,
            );
            target[j + 4] = _mm256_shuffle_epi8(
                _mm256_permute2x128_si256::<0x31>(transposed[j], transposed[j + 4]),
                swap,
            );
        }
    }
    words
}

#[target_feature(enable = "avx,ssse3")]
unsafe fn load_avx(data: [&[u8]; 4], offset: usize) -> [__m128i; 16] {
    let swap = _mm_set_epi8(12, 13, 14, 15, 8, 9, 10, 11, 4, 5, 6, 7, 0, 1, 2, 3);
    let mut words = [_mm_setzero_si128(); 16];
    for (group, target) in words.as_chunks_mut::<4>().0.iter_mut().enumerate() {
        // SAFETY: the caller supplies 64 available bytes at offset in each lane.
        let [r0, r1, r2, r3] = data
            .map(|lane| unsafe { _mm_loadu_si128(lane.as_ptr().add(offset + 16 * group).cast()) });
        let t0 = _mm_unpacklo_epi32(r0, r1);
        let t1 = _mm_unpacklo_epi32(r2, r3);
        let t2 = _mm_unpackhi_epi32(r0, r1);
        let t3 = _mm_unpackhi_epi32(r2, r3);
        target[0] = _mm_shuffle_epi8(_mm_unpacklo_epi64(t0, t1), swap);
        target[1] = _mm_shuffle_epi8(_mm_unpackhi_epi64(t0, t1), swap);
        target[2] = _mm_shuffle_epi8(_mm_unpacklo_epi64(t2, t3), swap);
        target[3] = _mm_shuffle_epi8(_mm_unpackhi_epi64(t2, t3), swap);
    }
    words
}

sha_lanes!(
    sha1_avx2,
    "avx2",
    8,
    __m256i,
    load_avx2,
    _mm256_loadu_si256,
    _mm256_storeu_si256,
    _mm256_set1_epi32,
    _mm256_add_epi32,
    _mm256_xor_si256,
    _mm256_and_si256,
    _mm256_or_si256,
    _mm256_slli_epi32,
    _mm256_srli_epi32
);
sha_lanes!(
    sha1_avx,
    "avx,ssse3",
    4,
    __m128i,
    load_avx,
    _mm_loadu_si128,
    _mm_storeu_si128,
    _mm_set1_epi32,
    _mm_add_epi32,
    _mm_xor_si128,
    _mm_and_si128,
    _mm_or_si128,
    _mm_slli_epi32,
    _mm_srli_epi32
);
