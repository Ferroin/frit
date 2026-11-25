/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

/*
 * SHA-1 and AES-128-CBC for the handwritten C of frit.native extension
 * modules.
 *
 * These are written for speed, not for resistance to side channels: the
 * portable implementation uses lookup tables indexed by key-dependent data,
 * which can leak the key through cache timing. They MUST therefore only be
 * used with keys that are not secret, such as the partition keys of Wii disc
 * images, which are stored in the images themselves.
 *
 * frit_native_crypto_init() selects an implementation of each primitive for
 * the processor that the process runs on. The implementations are listed in
 * frit_native_crypto.c, and every one of them produces the same results.
 */

#ifndef FRIT_NATIVE_CRYPTO_H
#define FRIT_NATIVE_CRYPTO_H

#include <stddef.h>
#include <stdint.h>

#define FRIT_NATIVE_CRYPTO_SHA1_BYTES 20
#define FRIT_NATIVE_CRYPTO_AES_BLOCK_BYTES 16
#define FRIT_NATIVE_CRYPTO_AES128_KEY_BYTES 16
#define FRIT_NATIVE_CRYPTO_AES128_SCHEDULE_BYTES 176

/*
 * The primitives that an implementation is selected for, as passed to
 * frit_native_crypto_implementation().
 */
typedef enum {
    FRIT_NATIVE_CRYPTO_SHA1,
    FRIT_NATIVE_CRYPTO_SHA1_MANY,
    FRIT_NATIVE_CRYPTO_AES,
} frit_native_crypto_primitive;

/*
 * An expanded AES-128 key: the encryption round keys, and the round keys of
 * the equivalent inverse cipher for decryption, each as 11 blocks of 16 bytes
 * in the byte order of FIPS 197. Every implementation uses this layout.
 */
typedef struct {
    _Alignas(16) uint8_t encrypt[FRIT_NATIVE_CRYPTO_AES128_SCHEDULE_BYTES];
    _Alignas(16) uint8_t decrypt[FRIT_NATIVE_CRYPTO_AES128_SCHEDULE_BYTES];
} frit_native_crypto_aes128_key;

/*
 * Select the implementations to use, and set up the state they share. It
 * MUST complete before any other function declared here is called, and MUST
 * NOT be called while any of them runs, so it SHOULD be called through
 * frit_native_call_once(). Afterwards, every function declared here MAY be
 * called from any thread at once.
 *
 * The environment variable FRIT_NATIVE_CRYPTO_DISABLE MAY name processor
 * features, separated by commas, that are then treated as unavailable, so
 * that the implementations used without them can be tested. The names are
 * those returned by frit_native_crypto_implementation(): "aesni", "shani",
 * "avx", "avx2", "armv8-aes", "armv8-sha1", and "neon".
 */
void frit_native_crypto_init(void);

/*
 * Return the name of the implementation selected for a primitive: "generic"
 * for the portable one, or else the name of the processor feature it uses.
 */
const char *frit_native_crypto_implementation(frit_native_crypto_primitive primitive);

/*
 * Compute the SHA-1 digest of `size` bytes at `data`.
 */
void frit_native_crypto_sha1(const uint8_t *data, size_t size, uint8_t digest[FRIT_NATIVE_CRYPTO_SHA1_BYTES]);

/*
 * Compute the SHA-1 digests of `count` messages of `size` bytes each, which
 * start `stride` bytes apart from `data`. The digests are stored one after
 * another at `digests`, which MUST NOT overlap with the messages. Independent
 * messages are hashed together where the processor allows it.
 */
void frit_native_crypto_sha1_many(const uint8_t *data, size_t stride, size_t size, size_t count, uint8_t *digests);

/*
 * Expand a 16-byte AES key.
 */
void frit_native_crypto_aes128_expand(frit_native_crypto_aes128_key *key, const uint8_t raw[FRIT_NATIVE_CRYPTO_AES128_KEY_BYTES]);

/*
 * Encrypt or decrypt `size` bytes, which MUST be a multiple of 16, with
 * AES-128 in CBC mode. `in` and `out` MAY be the same, but MUST NOT overlap
 * otherwise. `iv` is updated to the last block of ciphertext, so that a
 * longer message can be processed in parts.
 */
void frit_native_crypto_aes128_cbc_encrypt(
    const frit_native_crypto_aes128_key *key, uint8_t iv[FRIT_NATIVE_CRYPTO_AES_BLOCK_BYTES], const uint8_t *in, uint8_t *out, size_t size);
void frit_native_crypto_aes128_cbc_decrypt(
    const frit_native_crypto_aes128_key *key, uint8_t iv[FRIT_NATIVE_CRYPTO_AES_BLOCK_BYTES], const uint8_t *in, uint8_t *out, size_t size);

#endif
