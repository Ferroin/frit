/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#include "frit_native_crypto_x86_aesni.h"

#include <immintrin.h>

static __m128i load(const uint8_t *p)
{
    return _mm_loadu_si128((const __m128i *)(const void *)p);
}

static void store(uint8_t *p, __m128i value)
{
    _mm_storeu_si128((__m128i *)(void *)p, value);
}

void frit_native_crypto_x86_aesni_cbc_encrypt(
    const frit_native_crypto_aes128_key *key, uint8_t iv[16], const uint8_t *in, uint8_t *out, size_t blocks)
{
    __m128i keys[11];
    __m128i state = load(iv);

    for (unsigned i = 0; i < 11; i++) {
        keys[i] = load(key->encrypt + 16 * i);
    }
    for (; blocks; blocks--, in += 16, out += 16) {
        state = _mm_xor_si128(state, _mm_xor_si128(load(in), keys[0]));
        for (unsigned i = 1; i < 10; i++) {
            state = _mm_aesenc_si128(state, keys[i]);
        }
        state = _mm_aesenclast_si128(state, keys[10]);
        store(out, state);
    }
    store(iv, state);
}

/* The number of blocks that decryption works on at once, to hide the latency of the AES instructions. */
#define FRIT_NATIVE_AESNI_PARALLEL 8

void frit_native_crypto_x86_aesni_cbc_decrypt(
    const frit_native_crypto_aes128_key *key, uint8_t iv[16], const uint8_t *in, uint8_t *out, size_t blocks)
{
    __m128i keys[11];
    __m128i previous = load(iv);

    for (unsigned i = 0; i < 11; i++) {
        keys[i] = load(key->decrypt + 16 * i);
    }
    for (; blocks >= FRIT_NATIVE_AESNI_PARALLEL;
        blocks -= FRIT_NATIVE_AESNI_PARALLEL, in += 16 * FRIT_NATIVE_AESNI_PARALLEL, out += 16 * FRIT_NATIVE_AESNI_PARALLEL) {
        __m128i cipher[FRIT_NATIVE_AESNI_PARALLEL];
        __m128i state[FRIT_NATIVE_AESNI_PARALLEL];

        /* Every block is read before any is written, so that the data can be decrypted in place. */
        for (unsigned j = 0; j < FRIT_NATIVE_AESNI_PARALLEL; j++) {
            cipher[j] = load(in + 16 * j);
            state[j] = _mm_xor_si128(cipher[j], keys[0]);
        }
        for (unsigned i = 1; i < 10; i++) {
            for (unsigned j = 0; j < FRIT_NATIVE_AESNI_PARALLEL; j++) {
                state[j] = _mm_aesdec_si128(state[j], keys[i]);
            }
        }
        for (unsigned j = 0; j < FRIT_NATIVE_AESNI_PARALLEL; j++) {
            state[j] = _mm_aesdeclast_si128(state[j], keys[10]);
            store(out + 16 * j, _mm_xor_si128(state[j], j ? cipher[j - 1] : previous));
        }
        previous = cipher[FRIT_NATIVE_AESNI_PARALLEL - 1];
    }
    for (; blocks; blocks--, in += 16, out += 16) {
        __m128i cipher = load(in);
        __m128i state = _mm_xor_si128(cipher, keys[0]);

        for (unsigned i = 1; i < 10; i++) {
            state = _mm_aesdec_si128(state, keys[i]);
        }
        store(out, _mm_xor_si128(_mm_aesdeclast_si128(state, keys[10]), previous));
        previous = cipher;
    }
    store(iv, previous);
}
