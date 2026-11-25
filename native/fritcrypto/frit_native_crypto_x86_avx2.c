/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#include "frit_native_crypto_x86_avx2.h"

#include <immintrin.h>

#include "frit_native_crypto_lanes.h"

#define FRIT_NATIVE_AVX2_LANES FRIT_NATIVE_CRYPTO_X86_AVX2_LANES
#define FRIT_NATIVE_AVX2_ADD(a, b) _mm256_add_epi32((a), (b))
#define FRIT_NATIVE_AVX2_XOR(a, b) _mm256_xor_si256((a), (b))
#define FRIT_NATIVE_AVX2_AND(a, b) _mm256_and_si256((a), (b))
#define FRIT_NATIVE_AVX2_OR(a, b) _mm256_or_si256((a), (b))
#define FRIT_NATIVE_AVX2_ROTATE(a, n) _mm256_or_si256(_mm256_slli_epi32((a), (n)), _mm256_srli_epi32((a), 32 - (n)))
#define FRIT_NATIVE_AVX2_SPLAT(x) _mm256_set1_epi32((int)(x))
#define FRIT_NATIVE_AVX2_LOAD(p) _mm256_load_si256((const __m256i *)(const void *)(p))
#define FRIT_NATIVE_AVX2_STORE(p, a) _mm256_store_si256((__m256i *)(void *)(p), (a))

#define FRIT_NATIVE_AVX2_VECTOR __m256i
#define FRIT_NATIVE_AVX2_LOAD_WORDS(w, data, offset) load_words((w), (data), (offset))

/* Load 32 bytes of the block of each lane, and transpose them into one word of every lane in each of 8 vectors. */
static void load_words(__m256i w[16], const uint8_t *const *data, size_t offset)
{
    const __m256i swap = _mm256_set_epi8(12, 13, 14, 15, 8, 9, 10, 11, 4, 5, 6, 7, 0, 1, 2, 3, 12, 13, 14, 15, 8, 9, 10, 11, 4, 5, 6, 7, 0, 1, 2, 3);

    for (unsigned half = 0; half < 2; half++) {
        __m256i r[8];
        __m256i t[8];
        __m256i u[8];

        for (unsigned lane = 0; lane < 8; lane++) {
            r[lane] = _mm256_loadu_si256((const __m256i *)(const void *)(data[lane] + offset + 32 * half));
        }
        for (unsigned i = 0; i < 8; i += 4) {
            t[i] = _mm256_unpacklo_epi32(r[i], r[i + 1]);
            t[i + 1] = _mm256_unpackhi_epi32(r[i], r[i + 1]);
            t[i + 2] = _mm256_unpacklo_epi32(r[i + 2], r[i + 3]);
            t[i + 3] = _mm256_unpackhi_epi32(r[i + 2], r[i + 3]);
            /* Each 128-bit half of u[i + j] holds word j, or word j + 4 in the upper half, of 4 lanes. */
            u[i] = _mm256_unpacklo_epi64(t[i], t[i + 2]);
            u[i + 1] = _mm256_unpackhi_epi64(t[i], t[i + 2]);
            u[i + 2] = _mm256_unpacklo_epi64(t[i + 1], t[i + 3]);
            u[i + 3] = _mm256_unpackhi_epi64(t[i + 1], t[i + 3]);
        }
        for (unsigned j = 0; j < 4; j++) {
            w[8 * half + j] = _mm256_shuffle_epi8(_mm256_permute2x128_si256(u[j], u[j + 4], 0x20), swap);
            w[8 * half + j + 4] = _mm256_shuffle_epi8(_mm256_permute2x128_si256(u[j], u[j + 4], 0x31), swap);
        }
    }
}

FRIT_NATIVE_LANES_SHA1(sha1_lanes, FRIT_NATIVE_AVX2)

void frit_native_crypto_x86_avx2_sha1_lanes(uint32_t (*states)[5], const uint8_t *const *data, size_t blocks)
{
    sha1_lanes(states, data, blocks);
}
