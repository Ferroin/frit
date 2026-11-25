/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#include "frit_native_crypto_x86_shani.h"

#include <immintrin.h>

/*
 * Four rounds from round 16 on: e_in holds e for them, plus the message words,
 * and e_out receives the state that the next four rounds derive their e from.
 * The message schedule for later rounds is advanced at the same time; the
 * last rounds compute schedule words that are never used, which the compiler
 * removes.
 */
#define FRIT_NATIVE_SHANI_STEP(e_in, e_out, m0, m1, m2, m3, f)                                                                                      \
    do {                                                                                                                                            \
        (e_in) = _mm_sha1nexte_epu32((e_in), (m0));                                                                                                 \
        (e_out) = abcd;                                                                                                                             \
        (m1) = _mm_sha1msg2_epu32((m1), (m0));                                                                                                      \
        abcd = _mm_sha1rnds4_epu32(abcd, (e_in), (f));                                                                                              \
        (m3) = _mm_sha1msg1_epu32((m3), (m0));                                                                                                      \
        (m2) = _mm_xor_si128((m2), (m0));                                                                                                           \
    } while (0)

void frit_native_crypto_x86_shani_sha1_blocks(uint32_t state[5], const uint8_t *data, size_t blocks)
{
    /* Reverses the bytes of the block, which both swaps the bytes of each word and puts the first word in the top lane. */
    const __m128i reverse = _mm_set_epi8(0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15);
    __m128i abcd = _mm_shuffle_epi32(_mm_loadu_si128((const __m128i *)(const void *)state), 0x1b);
    __m128i e0 = _mm_set_epi32((int)state[4], 0, 0, 0);

    for (; blocks; blocks--, data += 64) {
        __m128i saved_abcd = abcd;
        __m128i saved_e = e0;
        __m128i e1;
        __m128i m0 = _mm_shuffle_epi8(_mm_loadu_si128((const __m128i *)(const void *)data), reverse);
        __m128i m1 = _mm_shuffle_epi8(_mm_loadu_si128((const __m128i *)(const void *)(data + 16)), reverse);
        __m128i m2 = _mm_shuffle_epi8(_mm_loadu_si128((const __m128i *)(const void *)(data + 32)), reverse);
        __m128i m3 = _mm_shuffle_epi8(_mm_loadu_si128((const __m128i *)(const void *)(data + 48)), reverse);

        /* Rounds 0 to 15, which use the message words as loaded. */
        e0 = _mm_add_epi32(e0, m0);
        e1 = abcd;
        abcd = _mm_sha1rnds4_epu32(abcd, e0, 0);
        e1 = _mm_sha1nexte_epu32(e1, m1);
        e0 = abcd;
        abcd = _mm_sha1rnds4_epu32(abcd, e1, 0);
        m0 = _mm_sha1msg1_epu32(m0, m1);
        e0 = _mm_sha1nexte_epu32(e0, m2);
        e1 = abcd;
        abcd = _mm_sha1rnds4_epu32(abcd, e0, 0);
        m1 = _mm_sha1msg1_epu32(m1, m2);
        m0 = _mm_xor_si128(m0, m2);
        e1 = _mm_sha1nexte_epu32(e1, m3);
        e0 = abcd;
        m0 = _mm_sha1msg2_epu32(m0, m3);
        abcd = _mm_sha1rnds4_epu32(abcd, e1, 0);
        m2 = _mm_sha1msg1_epu32(m2, m3);
        m1 = _mm_xor_si128(m1, m3);

        /* Rounds 16 to 79. */
        FRIT_NATIVE_SHANI_STEP(e0, e1, m0, m1, m2, m3, 0);
        FRIT_NATIVE_SHANI_STEP(e1, e0, m1, m2, m3, m0, 1);
        FRIT_NATIVE_SHANI_STEP(e0, e1, m2, m3, m0, m1, 1);
        FRIT_NATIVE_SHANI_STEP(e1, e0, m3, m0, m1, m2, 1);
        FRIT_NATIVE_SHANI_STEP(e0, e1, m0, m1, m2, m3, 1);
        FRIT_NATIVE_SHANI_STEP(e1, e0, m1, m2, m3, m0, 1);
        FRIT_NATIVE_SHANI_STEP(e0, e1, m2, m3, m0, m1, 2);
        FRIT_NATIVE_SHANI_STEP(e1, e0, m3, m0, m1, m2, 2);
        FRIT_NATIVE_SHANI_STEP(e0, e1, m0, m1, m2, m3, 2);
        FRIT_NATIVE_SHANI_STEP(e1, e0, m1, m2, m3, m0, 2);
        FRIT_NATIVE_SHANI_STEP(e0, e1, m2, m3, m0, m1, 2);
        FRIT_NATIVE_SHANI_STEP(e1, e0, m3, m0, m1, m2, 3);
        FRIT_NATIVE_SHANI_STEP(e0, e1, m0, m1, m2, m3, 3);
        FRIT_NATIVE_SHANI_STEP(e1, e0, m1, m2, m3, m0, 3);
        FRIT_NATIVE_SHANI_STEP(e0, e1, m2, m3, m0, m1, 3);
        FRIT_NATIVE_SHANI_STEP(e1, e0, m3, m0, m1, m2, 3);

        e0 = _mm_sha1nexte_epu32(e0, saved_e);
        abcd = _mm_add_epi32(abcd, saved_abcd);
    }
    _mm_storeu_si128((__m128i *)(void *)state, _mm_shuffle_epi32(abcd, 0x1b));
    state[4] = (uint32_t)_mm_extract_epi32(e0, 3);
}
