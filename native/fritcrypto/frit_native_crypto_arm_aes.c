/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#include "frit_native_crypto_arm_aes.h"

#include <arm_neon.h>

void frit_native_crypto_arm_aes_cbc_encrypt(const frit_native_crypto_aes128_key *key, uint8_t iv[16], const uint8_t *in, uint8_t *out, size_t blocks)
{
    uint8x16_t keys[11];
    uint8x16_t state = vld1q_u8(iv);

    for (unsigned i = 0; i < 11; i++) {
        keys[i] = vld1q_u8(key->encrypt + 16 * i);
    }
    /* AESE adds the round key before the S-box, so each round uses the key of the round before it. */
    for (; blocks; blocks--, in += 16, out += 16) {
        state = veorq_u8(state, vld1q_u8(in));
        for (unsigned i = 0; i < 9; i++) {
            state = vaesmcq_u8(vaeseq_u8(state, keys[i]));
        }
        state = veorq_u8(vaeseq_u8(state, keys[9]), keys[10]);
        vst1q_u8(out, state);
    }
    vst1q_u8(iv, state);
}

/* The number of blocks that decryption works on at once, to hide the latency of the AES instructions. */
#define FRIT_NATIVE_ARM_AES_PARALLEL 8

void frit_native_crypto_arm_aes_cbc_decrypt(const frit_native_crypto_aes128_key *key, uint8_t iv[16], const uint8_t *in, uint8_t *out, size_t blocks)
{
    uint8x16_t keys[11];
    uint8x16_t previous = vld1q_u8(iv);

    for (unsigned i = 0; i < 11; i++) {
        keys[i] = vld1q_u8(key->decrypt + 16 * i);
    }
    for (; blocks >= FRIT_NATIVE_ARM_AES_PARALLEL;
        blocks -= FRIT_NATIVE_ARM_AES_PARALLEL, in += 16 * FRIT_NATIVE_ARM_AES_PARALLEL, out += 16 * FRIT_NATIVE_ARM_AES_PARALLEL) {
        uint8x16_t cipher[FRIT_NATIVE_ARM_AES_PARALLEL];
        uint8x16_t state[FRIT_NATIVE_ARM_AES_PARALLEL];

        /* Every block is read before any is written, so that the data can be decrypted in place. */
        for (unsigned j = 0; j < FRIT_NATIVE_ARM_AES_PARALLEL; j++) {
            state[j] = cipher[j] = vld1q_u8(in + 16 * j);
        }
        for (unsigned i = 0; i < 9; i++) {
            for (unsigned j = 0; j < FRIT_NATIVE_ARM_AES_PARALLEL; j++) {
                state[j] = vaesimcq_u8(vaesdq_u8(state[j], keys[i]));
            }
        }
        for (unsigned j = 0; j < FRIT_NATIVE_ARM_AES_PARALLEL; j++) {
            state[j] = veorq_u8(vaesdq_u8(state[j], keys[9]), keys[10]);
            vst1q_u8(out + 16 * j, veorq_u8(state[j], j ? cipher[j - 1] : previous));
        }
        previous = cipher[FRIT_NATIVE_ARM_AES_PARALLEL - 1];
    }
    for (; blocks; blocks--, in += 16, out += 16) {
        uint8x16_t cipher = vld1q_u8(in);
        uint8x16_t state = cipher;

        for (unsigned i = 0; i < 9; i++) {
            state = vaesimcq_u8(vaesdq_u8(state, keys[i]));
        }
        vst1q_u8(out, veorq_u8(veorq_u8(vaesdq_u8(state, keys[9]), keys[10]), previous));
        previous = cipher;
    }
    vst1q_u8(iv, previous);
}
