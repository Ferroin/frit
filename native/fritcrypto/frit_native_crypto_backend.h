/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

/*
 * The interface between frit_native_crypto.c and the implementations of the
 * primitives, each of which lives in a source file of its own, so that it can
 * be compiled for the processor features it uses without the rest of the
 * library depending on them.
 */

#ifndef FRIT_NATIVE_CRYPTO_BACKEND_H
#define FRIT_NATIVE_CRYPTO_BACKEND_H

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "frit_native_crypto.h"

/* The most messages that an implementation of SHA-1 hashes together. */
#define FRIT_NATIVE_CRYPTO_MAX_LANES 8

/*
 * Process `blocks` 64-byte blocks of one message into the SHA-1 state.
 */
typedef void frit_native_crypto_sha1_blocks(uint32_t state[5], const uint8_t *data, size_t blocks);

/*
 * Process `blocks` 64-byte blocks of each of as many messages as the
 * implementation has lanes into their SHA-1 states, which hold the words of
 * each state together. data[i] points to the blocks of the message in lane i.
 */
typedef void frit_native_crypto_sha1_lanes(uint32_t (*states)[5], const uint8_t *const *data, size_t blocks);

/*
 * Encrypt or decrypt `blocks` 16-byte blocks in CBC mode, as described for
 * frit_native_crypto_aes128_cbc_encrypt().
 */
typedef void frit_native_crypto_aes128_cbc(const frit_native_crypto_aes128_key *key, uint8_t iv[16], const uint8_t *in, uint8_t *out, size_t blocks);

static inline uint32_t frit_native_crypto_load_be32(const uint8_t *p)
{
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | (uint32_t)p[3];
}

static inline void frit_native_crypto_store_be32(uint8_t *p, uint32_t value)
{
    p[0] = (uint8_t)(value >> 24);
    p[1] = (uint8_t)(value >> 16);
    p[2] = (uint8_t)(value >> 8);
    p[3] = (uint8_t)value;
}

static inline uint32_t frit_native_crypto_load_le32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static inline void frit_native_crypto_store_le32(uint8_t *p, uint32_t value)
{
    p[0] = (uint8_t)value;
    p[1] = (uint8_t)(value >> 8);
    p[2] = (uint8_t)(value >> 16);
    p[3] = (uint8_t)(value >> 24);
}

#endif
