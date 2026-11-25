/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#include "frit_native_crypto_cpu.h"

#if defined(__x86_64__) || defined(_M_X64)
#  if defined(_MSC_VER)
#    include <intrin.h>
#  else
#    include <cpuid.h>
#    include <immintrin.h>
#  endif

static void cpuid(unsigned leaf, unsigned subleaf, unsigned registers[4])
{
#  if defined(_MSC_VER)
    int values[4];

    __cpuidex(values, (int)leaf, (int)subleaf);
    for (unsigned i = 0; i < 4; i++) {
        registers[i] = (unsigned)values[i];
    }
#  else
    __cpuid_count(leaf, subleaf, registers[0], registers[1], registers[2], registers[3]);
#  endif
}

unsigned frit_native_crypto_cpu_features(void)
{
    unsigned registers[4];
    unsigned features = 0;
    unsigned highest;
    unsigned leaf1;
    unsigned leaf7 = 0;
    int vector_state = 0;

    cpuid(0, 0, registers);
    highest = registers[0];
    if (highest < 1) {
        return 0;
    }
    cpuid(1, 0, registers);
    leaf1 = registers[2];
    if (highest >= 7) {
        cpuid(7, 0, registers);
        leaf7 = registers[1];
    }
    /* The operating system has to save the AVX registers, which it reports through OSXSAVE and XCR0. */
    if (leaf1 & (1u << 27)) {
        vector_state = (_xgetbv(0) & 6) == 6;
    }
    if (leaf1 & (1u << 25)) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_AESNI;
    }
    if ((leaf7 & (1u << 29)) && (leaf1 & (1u << 9)) && (leaf1 & (1u << 19))) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_SHANI;
    }
    if (vector_state && (leaf1 & (1u << 28))) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_AVX;
        if (leaf7 & (1u << 5)) {
            features |= FRIT_NATIVE_CRYPTO_FEATURE_AVX2;
        }
    }
    return features;
}

#else

unsigned frit_native_crypto_cpu_features(void)
{
    return 0;
}

#endif
