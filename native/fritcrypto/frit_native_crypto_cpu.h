/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

/*
 * Detection of the processor features that implementations of the primitives
 * use.
 */

#ifndef FRIT_NATIVE_CRYPTO_CPU_H
#define FRIT_NATIVE_CRYPTO_CPU_H

/* The features, as bits of the value returned by frit_native_crypto_cpu_features(). */
enum {
    /* x86 AES-NI. */
    FRIT_NATIVE_CRYPTO_FEATURE_AESNI = 1 << 0,
    /* x86 SHA extensions, with the SSSE3 and SSE4.1 instructions that their use needs. */
    FRIT_NATIVE_CRYPTO_FEATURE_SHANI = 1 << 1,
    /* x86 AVX, enabled by the operating system. */
    FRIT_NATIVE_CRYPTO_FEATURE_AVX = 1 << 2,
    /* x86 AVX2, enabled by the operating system. */
    FRIT_NATIVE_CRYPTO_FEATURE_AVX2 = 1 << 3,
    /* The AES instructions of the Arm Cryptographic Extension. */
    FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_AES = 1 << 4,
    /* The SHA-1 instructions of the Arm Cryptographic Extension. */
    FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_SHA1 = 1 << 5,
    /* Arm NEON (Advanced SIMD). */
    FRIT_NATIVE_CRYPTO_FEATURE_NEON = 1 << 6,
};

/*
 * Return the features that the processor and the operating system support.
 * Features of other architectures are never reported.
 */
unsigned frit_native_crypto_cpu_features(void);

#endif
