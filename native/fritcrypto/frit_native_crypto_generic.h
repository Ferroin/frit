/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

/*
 * The portable implementation, which every processor can use.
 */

#ifndef FRIT_NATIVE_CRYPTO_GENERIC_H
#define FRIT_NATIVE_CRYPTO_GENERIC_H

#include "frit_native_crypto_backend.h"

/*
 * Build the lookup tables of the AES implementation. It MUST complete before
 * any other function declared here is called.
 */
void frit_native_crypto_generic_init(void);

/*
 * Expand an AES-128 key into the layout shared by every implementation.
 */
void frit_native_crypto_generic_aes128_expand(frit_native_crypto_aes128_key *key, const uint8_t raw[16]);

frit_native_crypto_sha1_blocks frit_native_crypto_generic_sha1_blocks;
frit_native_crypto_aes128_cbc frit_native_crypto_generic_aes128_cbc_encrypt;
frit_native_crypto_aes128_cbc frit_native_crypto_generic_aes128_cbc_decrypt;

#endif
