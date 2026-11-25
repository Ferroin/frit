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

#elif defined(__aarch64__) || defined(_M_ARM64) || defined(__arm__)
#  if defined(__linux__)
#    include <sys/auxv.h>
#  elif defined(__APPLE__)
#    include <sys/sysctl.h>
#  elif defined(_WIN32)
#    ifndef WIN32_LEAN_AND_MEAN
#      define WIN32_LEAN_AND_MEAN
#    endif
#    include <windows.h>
#  endif

/* The entries of the auxiliary vector and their bits on Linux, which older C libraries do not define. */
#  define FRIT_NATIVE_CRYPTO_AT_HWCAP 16
#  define FRIT_NATIVE_CRYPTO_AT_HWCAP2 26
#  define FRIT_NATIVE_CRYPTO_AARCH64_HWCAP_ASIMD (1ul << 1)
#  define FRIT_NATIVE_CRYPTO_AARCH64_HWCAP_AES (1ul << 3)
#  define FRIT_NATIVE_CRYPTO_AARCH64_HWCAP_SHA1 (1ul << 5)
#  define FRIT_NATIVE_CRYPTO_ARM_HWCAP_NEON (1ul << 12)
#  define FRIT_NATIVE_CRYPTO_ARM_HWCAP2_AES (1ul << 0)
#  define FRIT_NATIVE_CRYPTO_ARM_HWCAP2_SHA1 (1ul << 2)

#  if defined(__APPLE__)
/* Return whether a hw.optional sysctl reports a feature, or `fallback` if it does not exist, as in older versions of macOS. */
static int apple_feature(const char *name, int fallback)
{
    int value = 0;
    size_t size = sizeof(value);

    return sysctlbyname(name, &value, &size, NULL, 0) == 0 ? value != 0 : fallback;
}
#  endif

unsigned frit_native_crypto_cpu_features(void)
{
    unsigned features = 0;

#  if defined(__linux__) && defined(__aarch64__)
    unsigned long hwcap = getauxval(FRIT_NATIVE_CRYPTO_AT_HWCAP);

    if (hwcap & FRIT_NATIVE_CRYPTO_AARCH64_HWCAP_ASIMD) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_NEON;
    }
    if (hwcap & FRIT_NATIVE_CRYPTO_AARCH64_HWCAP_AES) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_AES;
    }
    if (hwcap & FRIT_NATIVE_CRYPTO_AARCH64_HWCAP_SHA1) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_SHA1;
    }
#  elif defined(__linux__)
    unsigned long hwcap = getauxval(FRIT_NATIVE_CRYPTO_AT_HWCAP);
    unsigned long hwcap2 = getauxval(FRIT_NATIVE_CRYPTO_AT_HWCAP2);

    if (hwcap & FRIT_NATIVE_CRYPTO_ARM_HWCAP_NEON) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_NEON;
    }
    if (hwcap2 & FRIT_NATIVE_CRYPTO_ARM_HWCAP2_AES) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_AES;
    }
    if (hwcap2 & FRIT_NATIVE_CRYPTO_ARM_HWCAP2_SHA1) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_SHA1;
    }
#  elif defined(__APPLE__) && defined(__aarch64__)
    /* Every Apple processor with 64-bit Arm has these features, which versions of macOS before 12 do not report. */
    features |= FRIT_NATIVE_CRYPTO_FEATURE_NEON;
    if (apple_feature("hw.optional.arm.FEAT_AES", 1)) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_AES;
    }
    if (apple_feature("hw.optional.arm.FEAT_SHA1", 1)) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_SHA1;
    }
#  elif defined(_WIN32) && (defined(_M_ARM64) || defined(__aarch64__))
    /* NEON is part of 64-bit Arm, and Windows only reports the AES and SHA instructions together. */
    features |= FRIT_NATIVE_CRYPTO_FEATURE_NEON;
    if (IsProcessorFeaturePresent(PF_ARM_V8_CRYPTO_INSTRUCTIONS_AVAILABLE)) {
        features |= FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_AES | FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_SHA1;
    }
#  elif defined(__aarch64__) || defined(_M_ARM64)
    /* NEON is part of 64-bit Arm. Other systems have no known way to report the Cryptographic Extension, which is not used. */
    features |= FRIT_NATIVE_CRYPTO_FEATURE_NEON;
#  endif
    return features;
}

#else

unsigned frit_native_crypto_cpu_features(void)
{
    return 0;
}

#endif
