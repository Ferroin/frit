/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#include "frit_native_crypto.h"

#if defined(_WIN32)
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  include <windows.h>
#else
#  include <stdlib.h>
#endif
#include <string.h>

#include "frit_native_crypto_backend.h"
#include "frit_native_crypto_cpu.h"
#include "frit_native_crypto_generic.h"
#if defined(FRIT_NATIVE_CRYPTO_HAVE_X86_AESNI)
#  include "frit_native_crypto_x86_aesni.h"
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_X86_SHANI)
#  include "frit_native_crypto_x86_shani.h"
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_X86_AVX)
#  include "frit_native_crypto_x86_avx.h"
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_X86_AVX2)
#  include "frit_native_crypto_x86_avx2.h"
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_ARM_AES)
#  include "frit_native_crypto_arm_aes.h"
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_ARM_SHA1)
#  include "frit_native_crypto_arm_sha1.h"
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_ARM_NEON)
#  include "frit_native_crypto_arm_neon.h"
#endif

/*
 * The implementations of each primitive, most preferred first. Each is only
 * compiled in if the compiler supports the features it needs, which the build
 * reports through the FRIT_NATIVE_CRYPTO_HAVE_* macros, and only selected if
 * the processor has those features. The portable implementation, which needs
 * none, comes last.
 */
typedef struct {
    const char *name;
    unsigned features;
    frit_native_crypto_sha1_blocks *blocks;
} sha1_implementation;

static const sha1_implementation sha1_implementations[] = {
#if defined(FRIT_NATIVE_CRYPTO_HAVE_X86_SHANI)
    {"shani", FRIT_NATIVE_CRYPTO_FEATURE_SHANI, frit_native_crypto_x86_shani_sha1_blocks},
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_ARM_SHA1)
    {"armv8-sha1", FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_SHA1, frit_native_crypto_arm_sha1_blocks},
#endif
    {"generic", 0, frit_native_crypto_generic_sha1_blocks},
};

/*
 * Implementations of SHA-1 over many messages. One without a function hashes
 * the messages one by one with the selected implementation of SHA-1, which is
 * faster than hashing them together where the processor has instructions for
 * SHA-1 itself.
 */
typedef struct {
    const char *name;
    unsigned features;
    frit_native_crypto_sha1_lanes *lanes;
    unsigned count;
} sha1_many_implementation;

static const sha1_many_implementation sha1_many_implementations[] = {
/* On a Zen 2 processor, AVX2 hashes 1 KiB messages about 1.5 times as fast as the SHA extensions, which hash about 1.1 times as
 * fast as AVX. */
#if defined(FRIT_NATIVE_CRYPTO_HAVE_X86_AVX2)
    {"avx2", FRIT_NATIVE_CRYPTO_FEATURE_AVX2, frit_native_crypto_x86_avx2_sha1_lanes, FRIT_NATIVE_CRYPTO_X86_AVX2_LANES},
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_X86_SHANI)
    {"shani", FRIT_NATIVE_CRYPTO_FEATURE_SHANI, NULL, 1},
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_X86_AVX)
    {"avx", FRIT_NATIVE_CRYPTO_FEATURE_AVX, frit_native_crypto_x86_avx_sha1_lanes, FRIT_NATIVE_CRYPTO_X86_AVX_LANES},
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_ARM_SHA1)
    {"armv8-sha1", FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_SHA1, NULL, 1},
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_ARM_NEON)
    {"neon", FRIT_NATIVE_CRYPTO_FEATURE_NEON, frit_native_crypto_arm_neon_sha1_lanes, FRIT_NATIVE_CRYPTO_ARM_NEON_LANES},
#endif
    {"generic", 0, NULL, 1},
};

typedef struct {
    const char *name;
    unsigned features;
    frit_native_crypto_aes128_cbc *encrypt;
    frit_native_crypto_aes128_cbc *decrypt;
} aes_implementation;

static const aes_implementation aes_implementations[] = {
#if defined(FRIT_NATIVE_CRYPTO_HAVE_X86_AESNI)
    {"aesni", FRIT_NATIVE_CRYPTO_FEATURE_AESNI, frit_native_crypto_x86_aesni_cbc_encrypt, frit_native_crypto_x86_aesni_cbc_decrypt},
#endif
#if defined(FRIT_NATIVE_CRYPTO_HAVE_ARM_AES)
    {"armv8-aes", FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_AES, frit_native_crypto_arm_aes_cbc_encrypt, frit_native_crypto_arm_aes_cbc_decrypt},
#endif
    {"generic", 0, frit_native_crypto_generic_aes128_cbc_encrypt, frit_native_crypto_generic_aes128_cbc_decrypt},
};

/* The names of the features, as accepted in FRIT_NATIVE_CRYPTO_DISABLE. */
static const struct {
    const char *name;
    unsigned feature;
} feature_names[] = {
    {"aesni", FRIT_NATIVE_CRYPTO_FEATURE_AESNI},
    {"shani", FRIT_NATIVE_CRYPTO_FEATURE_SHANI},
    {"avx", FRIT_NATIVE_CRYPTO_FEATURE_AVX},
    {"avx2", FRIT_NATIVE_CRYPTO_FEATURE_AVX2},
    {"armv8-aes", FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_AES},
    {"armv8-sha1", FRIT_NATIVE_CRYPTO_FEATURE_ARMV8_SHA1},
    {"neon", FRIT_NATIVE_CRYPTO_FEATURE_NEON},
};

/*
 * The selected implementation of each primitive. They are only written by
 * frit_native_crypto_init(), which MUST complete before anything reads them.
 */
static struct {
    const sha1_implementation *sha1;
    const sha1_many_implementation *sha1_many;
    const aes_implementation *aes;
} selected = {
    &sha1_implementations[sizeof(sha1_implementations) / sizeof(sha1_implementations[0]) - 1],
    &sha1_many_implementations[sizeof(sha1_many_implementations) / sizeof(sha1_many_implementations[0]) - 1],
    &aes_implementations[sizeof(aes_implementations) / sizeof(aes_implementations[0]) - 1],
};

/* Return the features named in FRIT_NATIVE_CRYPTO_DISABLE. Unknown names are ignored. */
static unsigned disabled_features(void)
{
#if defined(_WIN32)
    /* getenv() is deprecated by the C runtime of MSVC. A value too long for the buffer cannot name only known features. */
    char buffer[256];
    DWORD stored = GetEnvironmentVariableA("FRIT_NATIVE_CRYPTO_DISABLE", buffer, (DWORD)sizeof(buffer));
    const char *names = stored && stored < sizeof(buffer) ? buffer : NULL;
#else
    const char *names = getenv("FRIT_NATIVE_CRYPTO_DISABLE");
#endif
    unsigned disabled = 0;

    while (names && *names) {
        size_t length = strcspn(names, ",");
        for (size_t i = 0; i < sizeof(feature_names) / sizeof(feature_names[0]); i++) {
            if (strlen(feature_names[i].name) == length && strncmp(names, feature_names[i].name, length) == 0) {
                disabled |= feature_names[i].feature;
            }
        }
        names += length;
        if (*names) {
            names++;
        }
    }
    return disabled;
}

/* Select the first implementation in a list whose features are all available. */
#define FRIT_NATIVE_SELECT(field, implementations, available)                                                                                       \
    do {                                                                                                                                            \
        for (size_t i = 0; i < sizeof(implementations) / sizeof((implementations)[0]); i++) {                                                       \
            if (((implementations)[i].features & (available)) == (implementations)[i].features) {                                                   \
                selected.field = &(implementations)[i];                                                                                             \
                break;                                                                                                                              \
            }                                                                                                                                       \
        }                                                                                                                                           \
    } while (0)

void frit_native_crypto_init(void)
{
    unsigned features = frit_native_crypto_cpu_features() & ~disabled_features();

    frit_native_crypto_generic_init();
    FRIT_NATIVE_SELECT(sha1, sha1_implementations, features);
    FRIT_NATIVE_SELECT(sha1_many, sha1_many_implementations, features);
    FRIT_NATIVE_SELECT(aes, aes_implementations, features);
}

const char *frit_native_crypto_implementation(frit_native_crypto_primitive primitive)
{
    switch (primitive) {
    case FRIT_NATIVE_CRYPTO_SHA1:
        return selected.sha1->name;
    case FRIT_NATIVE_CRYPTO_SHA1_MANY:
        return selected.sha1_many->name;
    case FRIT_NATIVE_CRYPTO_AES:
        return selected.aes->name;
    }
    return NULL;
}

static const uint32_t sha1_initial_state[5] = {0x67452301u, 0xefcdab89u, 0x98badcfeu, 0x10325476u, 0xc3d2e1f0u};

/*
 * Write the padded final blocks of a message of `size` bytes whose last
 * `size % 64` bytes are at `rest` into `tail`, which MUST hold 128 bytes, and
 * return how many blocks they take.
 */
static size_t sha1_tail(const uint8_t *rest, size_t size, uint8_t tail[128])
{
    size_t partial = size % 64;
    size_t blocks = partial < 56 ? 1 : 2;
    uint64_t bits = (uint64_t)size * 8;

    memset(tail, 0, 128);
    memcpy(tail, rest, partial);
    tail[partial] = 0x80;
    frit_native_crypto_store_be32(tail + blocks * 64 - 8, (uint32_t)(bits >> 32));
    frit_native_crypto_store_be32(tail + blocks * 64 - 4, (uint32_t)bits);
    return blocks;
}

void frit_native_crypto_sha1(const uint8_t *data, size_t size, uint8_t digest[FRIT_NATIVE_CRYPTO_SHA1_BYTES])
{
    uint32_t state[5];
    uint8_t tail[128];
    size_t whole = size / 64;

    memcpy(state, sha1_initial_state, sizeof(state));
    selected.sha1->blocks(state, data, whole);
    selected.sha1->blocks(state, tail, sha1_tail(data + whole * 64, size, tail));
    for (unsigned i = 0; i < 5; i++) {
        frit_native_crypto_store_be32(digest + 4 * i, state[i]);
    }
}

void frit_native_crypto_sha1_many(const uint8_t *data, size_t stride, size_t size, size_t count, uint8_t *digests)
{
    unsigned lanes = selected.sha1_many->count;
    size_t whole = size / 64;

    for (; lanes > 1 && count >= lanes; count -= lanes, data += lanes * stride, digests += lanes * FRIT_NATIVE_CRYPTO_SHA1_BYTES) {
        uint32_t states[FRIT_NATIVE_CRYPTO_MAX_LANES][5];
        uint8_t tails[FRIT_NATIVE_CRYPTO_MAX_LANES][128];
        const uint8_t *messages[FRIT_NATIVE_CRYPTO_MAX_LANES];
        size_t tail_blocks = 0;

        for (unsigned lane = 0; lane < lanes; lane++) {
            memcpy(states[lane], sha1_initial_state, sizeof(states[lane]));
            messages[lane] = data + lane * stride;
            tail_blocks = sha1_tail(messages[lane] + whole * 64, size, tails[lane]);
        }
        selected.sha1_many->lanes(states, messages, whole);
        for (unsigned lane = 0; lane < lanes; lane++) {
            messages[lane] = tails[lane];
        }
        selected.sha1_many->lanes(states, messages, tail_blocks);
        for (unsigned lane = 0; lane < lanes; lane++) {
            for (unsigned i = 0; i < 5; i++) {
                frit_native_crypto_store_be32(digests + lane * FRIT_NATIVE_CRYPTO_SHA1_BYTES + 4 * i, states[lane][i]);
            }
        }
    }
    for (; count; count--, data += stride, digests += FRIT_NATIVE_CRYPTO_SHA1_BYTES) {
        frit_native_crypto_sha1(data, size, digests);
    }
}

void frit_native_crypto_aes128_expand(frit_native_crypto_aes128_key *key, const uint8_t raw[FRIT_NATIVE_CRYPTO_AES128_KEY_BYTES])
{
    frit_native_crypto_generic_aes128_expand(key, raw);
}

void frit_native_crypto_aes128_cbc_encrypt(
    const frit_native_crypto_aes128_key *key, uint8_t iv[FRIT_NATIVE_CRYPTO_AES_BLOCK_BYTES], const uint8_t *in, uint8_t *out, size_t size)
{
    selected.aes->encrypt(key, iv, in, out, size / FRIT_NATIVE_CRYPTO_AES_BLOCK_BYTES);
}

void frit_native_crypto_aes128_cbc_decrypt(
    const frit_native_crypto_aes128_key *key, uint8_t iv[FRIT_NATIVE_CRYPTO_AES_BLOCK_BYTES], const uint8_t *in, uint8_t *out, size_t size)
{
    selected.aes->decrypt(key, iv, in, out, size / FRIT_NATIVE_CRYPTO_AES_BLOCK_BYTES);
}
