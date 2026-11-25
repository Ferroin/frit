/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#ifndef FRIT_NATIVE_CRYPTO_ARM_SHA1_H
#define FRIT_NATIVE_CRYPTO_ARM_SHA1_H

#include "frit_native_crypto_backend.h"

/*
 * SHA-1 with the SHA-1 instructions of the Arm Cryptographic Extension, which
 * MUST only be called if the processor has
 * FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_SHA1.
 */
frit_native_crypto_sha1_blocks frit_native_crypto_arm_sha1_blocks;

#endif
