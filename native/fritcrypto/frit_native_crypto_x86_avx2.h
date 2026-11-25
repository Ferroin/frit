/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#ifndef FRIT_NATIVE_CRYPTO_X86_AVX2_H
#define FRIT_NATIVE_CRYPTO_X86_AVX2_H

#include "frit_native_crypto_backend.h"

/*
 * SHA-1 of 8 messages at once with AVX2, which MUST only be called if the
 * processor has FRIT_NATIVE_CRYPTO_FEATURE_AVX2.
 */
#define FRIT_NATIVE_CRYPTO_X86_AVX2_LANES 8

frit_native_crypto_sha1_lanes frit_native_crypto_x86_avx2_sha1_lanes;

#endif
