/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#ifndef FRIT_NATIVE_CRYPTO_X86_SHANI_H
#define FRIT_NATIVE_CRYPTO_X86_SHANI_H

#include "frit_native_crypto_backend.h"

/*
 * SHA-1 with the SHA extensions, which MUST only be called if the processor
 * has FRIT_NATIVE_CRYPTO_FEATURE_SHANI.
 */
frit_native_crypto_sha1_blocks frit_native_crypto_x86_shani_sha1_blocks;

#endif
