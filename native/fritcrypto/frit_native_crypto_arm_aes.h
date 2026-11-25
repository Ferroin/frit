/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#ifndef FRIT_NATIVE_CRYPTO_ARM_AES_H
#define FRIT_NATIVE_CRYPTO_ARM_AES_H

#include "frit_native_crypto_backend.h"

/*
 * AES-128-CBC with the AES instructions of the Arm Cryptographic Extension,
 * which MUST only be called if the processor has
 * FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_AES. Decryption works on 8 blocks at once.
 */
frit_native_crypto_aes128_cbc frit_native_crypto_arm_aes_cbc_encrypt;
frit_native_crypto_aes128_cbc frit_native_crypto_arm_aes_cbc_decrypt;

#endif
