/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#include "frit_native_crypto.h"

#include "frit_native_crypto_backend.h"
#include "frit_native_crypto_generic.h"

/*
 * The selected implementation of each primitive. They are only written by
 * frit_native_crypto_init(), which MUST complete before anything reads them.
 */
static struct {
    const char *sha1_name;
    frit_native_crypto_sha1_blocks *sha1_blocks;
    const char *sha1_many_name;
    frit_native_crypto_sha1_lanes *sha1_lanes;
    unsigned lanes;
    const char *aes_name;
    frit_native_crypto_aes128_cbc *cbc_encrypt;
    frit_native_crypto_aes128_cbc *cbc_decrypt;
} selected;

void frit_native_crypto_init(void)
{
    frit_native_crypto_generic_init();
    selected.sha1_name = "generic";
    selected.sha1_blocks = frit_native_crypto_generic_sha1_blocks;
    selected.sha1_many_name = "generic";
    selected.sha1_lanes = NULL;
    selected.lanes = 1;
    selected.aes_name = "generic";
    selected.cbc_encrypt = frit_native_crypto_generic_aes128_cbc_encrypt;
    selected.cbc_decrypt = frit_native_crypto_generic_aes128_cbc_decrypt;
}

const char *frit_native_crypto_implementation(frit_native_crypto_primitive primitive)
{
    switch (primitive) {
    case FRIT_NATIVE_CRYPTO_SHA1:
        return selected.sha1_name;
    case FRIT_NATIVE_CRYPTO_SHA1_MANY:
        return selected.sha1_many_name;
    case FRIT_NATIVE_CRYPTO_AES:
        return selected.aes_name;
    }
    return NULL;
}

static const uint32_t sha1_initial_state[5] = {0x67452301u, 0xefcdab89u, 0x98badcfeu, 0x10325476u, 0xc3d2e1f0u};

/*
 * Write the padded final blocks of a message of `size` bytes whose last
 * `size % 64` bytes are at `rest` into `tail`, which MUST hold 128 bytes, and
 * return how many blocks they take.
 */
static size_t sha1_tail(const uint8_t *rest, size_t size, uint8_t tail[128])
{
    size_t partial = size % 64;
    size_t blocks = partial < 56 ? 1 : 2;
    uint64_t bits = (uint64_t)size * 8;

    memset(tail, 0, 128);
    memcpy(tail, rest, partial);
    tail[partial] = 0x80;
    frit_native_crypto_store_be32(tail + blocks * 64 - 8, (uint32_t)(bits >> 32));
    frit_native_crypto_store_be32(tail + blocks * 64 - 4, (uint32_t)bits);
    return blocks;
}

void frit_native_crypto_sha1(const uint8_t *data, size_t size, uint8_t digest[FRIT_NATIVE_CRYPTO_SHA1_BYTES])
{
    uint32_t state[5];
    uint8_t tail[128];
    size_t whole = size / 64;

    memcpy(state, sha1_initial_state, sizeof(state));
    selected.sha1_blocks(state, data, whole);
    selected.sha1_blocks(state, tail, sha1_tail(data + whole * 64, size, tail));
    for (unsigned i = 0; i < 5; i++) {
        frit_native_crypto_store_be32(digest + 4 * i, state[i]);
    }
}

void frit_native_crypto_sha1_many(const uint8_t *data, size_t stride, size_t size, size_t count, uint8_t *digests)
{
    unsigned lanes = selected.lanes;
    size_t whole = size / 64;

    for (; lanes > 1 && count >= lanes; count -= lanes, data += lanes * stride, digests += lanes * FRIT_NATIVE_CRYPTO_SHA1_BYTES) {
        uint32_t states[FRIT_NATIVE_CRYPTO_MAX_LANES][5];
        uint8_t tails[FRIT_NATIVE_CRYPTO_MAX_LANES][128];
        const uint8_t *messages[FRIT_NATIVE_CRYPTO_MAX_LANES];
        size_t tail_blocks = 0;

        for (unsigned lane = 0; lane < lanes; lane++) {
            memcpy(states[lane], sha1_initial_state, sizeof(states[lane]));
            messages[lane] = data + lane * stride;
            tail_blocks = sha1_tail(messages[lane] + whole * 64, size, tails[lane]);
        }
        selected.sha1_lanes(states, messages, whole);
        for (unsigned lane = 0; lane < lanes; lane++) {
            messages[lane] = tails[lane];
        }
        selected.sha1_lanes(states, messages, tail_blocks);
        for (unsigned lane = 0; lane < lanes; lane++) {
            for (unsigned i = 0; i < 5; i++) {
                frit_native_crypto_store_be32(digests + lane * FRIT_NATIVE_CRYPTO_SHA1_BYTES + 4 * i, states[lane][i]);
            }
        }
    }
    for (; count; count--, data += stride, digests += FRIT_NATIVE_CRYPTO_SHA1_BYTES) {
        frit_native_crypto_sha1(data, size, digests);
    }
}

void frit_native_crypto_aes128_expand(frit_native_crypto_aes128_key *key, const uint8_t raw[FRIT_NATIVE_CRYPTO_AES128_KEY_BYTES])
{
    frit_native_crypto_generic_aes128_expand(key, raw);
}

void frit_native_crypto_aes128_cbc_encrypt(
    const frit_native_crypto_aes128_key *key, uint8_t iv[FRIT_NATIVE_CRYPTO_AES_BLOCK_BYTES], const uint8_t *in, uint8_t *out, size_t size)
{
    selected.cbc_encrypt(key, iv, in, out, size / FRIT_NATIVE_CRYPTO_AES_BLOCK_BYTES);
}

void frit_native_crypto_aes128_cbc_decrypt(
    const frit_native_crypto_aes128_key *key, uint8_t iv[FRIT_NATIVE_CRYPTO_AES_BLOCK_BYTES], const uint8_t *in, uint8_t *out, size_t size)
{
    selected.cbc_decrypt(key, iv, in, out, size / FRIT_NATIVE_CRYPTO_AES_BLOCK_BYTES);
}
