/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#include "frit_native_crypto_x86_avx.h"

#include <immintrin.h>

#include "frit_native_crypto_lanes.h"

#define FRIT_NATIVE_AVX_LANES FRIT_NATIVE_CRYPTO_X86_AVX_LANES
#define FRIT_NATIVE_AVX_ADD(a, b) _mm_add_epi32((a), (b))
#define FRIT_NATIVE_AVX_XOR(a, b) _mm_xor_si128((a), (b))
#define FRIT_NATIVE_AVX_AND(a, b) _mm_and_si128((a), (b))
#define FRIT_NATIVE_AVX_OR(a, b) _mm_or_si128((a), (b))
#define FRIT_NATIVE_AVX_ROTATE(a, n) _mm_or_si128(_mm_slli_epi32((a), (n)), _mm_srli_epi32((a), 32 - (n)))
#define FRIT_NATIVE_AVX_SPLAT(x) _mm_set1_epi32((int)(x))
#define FRIT_NATIVE_AVX_LOAD(p) _mm_load_si128((const __m128i *)(const void *)(p))
#define FRIT_NATIVE_AVX_STORE(p, a) _mm_store_si128((__m128i *)(void *)(p), (a))

#define FRIT_NATIVE_AVX_VECTOR __m128i
#define FRIT_NATIVE_AVX_LOAD_WORDS(w, data, offset) load_words((w), (data), (offset))

/* Load 16 bytes of the block of each lane, and transpose them into one word of every lane in each of 4 vectors. */
static void load_words(__m128i w[16], const uint8_t *const *data, size_t offset)
{
    const __m128i swap = _mm_set_epi8(12, 13, 14, 15, 8, 9, 10, 11, 4, 5, 6, 7, 0, 1, 2, 3);

    for (unsigned group = 0; group < 4; group++) {
        __m128i r0 = _mm_loadu_si128((const __m128i *)(const void *)(data[0] + offset + 16 * group));
        __m128i r1 = _mm_loadu_si128((const __m128i *)(const void *)(data[1] + offset + 16 * group));
        __m128i r2 = _mm_loadu_si128((const __m128i *)(const void *)(data[2] + offset + 16 * group));
        __m128i r3 = _mm_loadu_si128((const __m128i *)(const void *)(data[3] + offset + 16 * group));
        __m128i t0 = _mm_unpacklo_epi32(r0, r1);
        __m128i t1 = _mm_unpacklo_epi32(r2, r3);
        __m128i t2 = _mm_unpackhi_epi32(r0, r1);
        __m128i t3 = _mm_unpackhi_epi32(r2, r3);

        w[4 * group] = _mm_shuffle_epi8(_mm_unpacklo_epi64(t0, t1), swap);
        w[4 * group + 1] = _mm_shuffle_epi8(_mm_unpackhi_epi64(t0, t1), swap);
        w[4 * group + 2] = _mm_shuffle_epi8(_mm_unpacklo_epi64(t2, t3), swap);
        w[4 * group + 3] = _mm_shuffle_epi8(_mm_unpackhi_epi64(t2, t3), swap);
    }
}

FRIT_NATIVE_LANES_SHA1(sha1_lanes, FRIT_NATIVE_AVX)

void frit_native_crypto_x86_avx_sha1_lanes(uint32_t (*states)[5], const uint8_t *const *data, size_t blocks)
{
    sha1_lanes(states, data, blocks);
}
