/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#ifndef FRIT_NATIVE_CRYPTO_X86_AVX_H
#define FRIT_NATIVE_CRYPTO_X86_AVX_H

#include "frit_native_crypto_backend.h"

/*
 * SHA-1 of 4 messages at once with AVX, which MUST only be called if the
 * processor has FRIT_NATIVE_CRYPTO_FEATURE_AVX.
 */
#define FRIT_NATIVE_CRYPTO_X86_AVX_LANES 4

frit_native_crypto_sha1_lanes frit_native_crypto_x86_avx_sha1_lanes;

#endif
