/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#include "frit_native_crypto_arm_sha1.h"

#include <arm_neon.h>

/*
 * Four rounds g * 4 to g * 4 + 3 with the operation `op` and constant `k`.
 * From g = 4 on, the message words for them are computed from those of the
 * 4 rounds before, whose slot in m they replace.
 */
#define FRIT_NATIVE_ARM_SHA1_STEP(g, op, k)                                                                                                         \
    do {                                                                                                                                            \
        uint32x4_t words;                                                                                                                           \
        uint32_t next;                                                                                                                              \
                                                                                                                                                    \
        if ((g) >= 4) {                                                                                                                             \
            m[(g) % 4] = vsha1su1q_u32(vsha1su0q_u32(m[(g) % 4], m[((g) + 1) % 4], m[((g) + 2) % 4]), m[((g) + 3) % 4]);                            \
        }                                                                                                                                           \
        words = vaddq_u32(m[(g) % 4], vdupq_n_u32(k));                                                                                              \
        next = vsha1h_u32(vgetq_lane_u32(abcd, 0));                                                                                                 \
        abcd = op(abcd, e, words);                                                                                                                  \
        e = next;                                                                                                                                   \
    } while (0)

void frit_native_crypto_arm_sha1_blocks(uint32_t state[5], const uint8_t *data, size_t blocks)
{
    uint32x4_t abcd = vld1q_u32(state);
    uint32_t e = state[4];

    for (; blocks; blocks--, data += 64) {
        uint32x4_t saved_abcd = abcd;
        uint32_t saved_e = e;
        uint32x4_t m[4];

        for (unsigned i = 0; i < 4; i++) {
            m[i] = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(data + 16 * i)));
        }
        FRIT_NATIVE_ARM_SHA1_STEP(0, vsha1cq_u32, 0x5a827999u);
        FRIT_NATIVE_ARM_SHA1_STEP(1, vsha1cq_u32, 0x5a827999u);
        FRIT_NATIVE_ARM_SHA1_STEP(2, vsha1cq_u32, 0x5a827999u);
        FRIT_NATIVE_ARM_SHA1_STEP(3, vsha1cq_u32, 0x5a827999u);
        FRIT_NATIVE_ARM_SHA1_STEP(4, vsha1cq_u32, 0x5a827999u);
        FRIT_NATIVE_ARM_SHA1_STEP(5, vsha1pq_u32, 0x6ed9eba1u);
        FRIT_NATIVE_ARM_SHA1_STEP(6, vsha1pq_u32, 0x6ed9eba1u);
        FRIT_NATIVE_ARM_SHA1_STEP(7, vsha1pq_u32, 0x6ed9eba1u);
        FRIT_NATIVE_ARM_SHA1_STEP(8, vsha1pq_u32, 0x6ed9eba1u);
        FRIT_NATIVE_ARM_SHA1_STEP(9, vsha1pq_u32, 0x6ed9eba1u);
        FRIT_NATIVE_ARM_SHA1_STEP(10, vsha1mq_u32, 0x8f1bbcdcu);
        FRIT_NATIVE_ARM_SHA1_STEP(11, vsha1mq_u32, 0x8f1bbcdcu);
        FRIT_NATIVE_ARM_SHA1_STEP(12, vsha1mq_u32, 0x8f1bbcdcu);
        FRIT_NATIVE_ARM_SHA1_STEP(13, vsha1mq_u32, 0x8f1bbcdcu);
        FRIT_NATIVE_ARM_SHA1_STEP(14, vsha1mq_u32, 0x8f1bbcdcu);
        FRIT_NATIVE_ARM_SHA1_STEP(15, vsha1pq_u32, 0xca62c1d6u);
        FRIT_NATIVE_ARM_SHA1_STEP(16, vsha1pq_u32, 0xca62c1d6u);
        FRIT_NATIVE_ARM_SHA1_STEP(17, vsha1pq_u32, 0xca62c1d6u);
        FRIT_NATIVE_ARM_SHA1_STEP(18, vsha1pq_u32, 0xca62c1d6u);
        FRIT_NATIVE_ARM_SHA1_STEP(19, vsha1pq_u32, 0xca62c1d6u);
        abcd = vaddq_u32(abcd, saved_abcd);
        e += saved_e;
    }
    vst1q_u32(state, abcd);
    state[4] = e;
}
