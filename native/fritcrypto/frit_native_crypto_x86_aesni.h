/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#ifndef FRIT_NATIVE_CRYPTO_X86_AESNI_H
#define FRIT_NATIVE_CRYPTO_X86_AESNI_H

#include "frit_native_crypto_backend.h"

/*
 * AES-128-CBC with AES-NI, which MUST only be called if the processor has
 * FRIT_NATIVE_CRYPTO_FEATURE_AESNI. Decryption works on 8 blocks at once.
 */
frit_native_crypto_aes128_cbc frit_native_crypto_x86_aesni_cbc_encrypt;
frit_native_crypto_aes128_cbc frit_native_crypto_x86_aesni_cbc_decrypt;

#endif
