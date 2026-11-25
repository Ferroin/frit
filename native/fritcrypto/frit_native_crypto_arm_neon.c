/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#include "frit_native_crypto_arm_neon.h"

#include <arm_neon.h>

#include "frit_native_crypto_lanes.h"

#define FRIT_NATIVE_NEON_LANES FRIT_NATIVE_CRYPTO_ARM_NEON_LANES
#define FRIT_NATIVE_NEON_VECTOR uint32x4_t
#define FRIT_NATIVE_NEON_ADD(a, b) vaddq_u32((a), (b))
#define FRIT_NATIVE_NEON_XOR(a, b) veorq_u32((a), (b))
#define FRIT_NATIVE_NEON_AND(a, b) vandq_u32((a), (b))
#define FRIT_NATIVE_NEON_OR(a, b) vorrq_u32((a), (b))
#define FRIT_NATIVE_NEON_ROTATE(a, n) vsliq_n_u32(vshrq_n_u32((a), 32 - (n)), (a), (n))
#define FRIT_NATIVE_NEON_SPLAT(x) vdupq_n_u32(x)
#define FRIT_NATIVE_NEON_LOAD(p) vld1q_u32(p)
#define FRIT_NATIVE_NEON_STORE(p, a) vst1q_u32((p), (a))
#define FRIT_NATIVE_NEON_LOAD_WORDS(w, data, offset) load_words((w), (data), (offset))

/* Load 16 bytes of the block of each lane, and transpose them into one word of every lane in each of 4 vectors. */
static void load_words(uint32x4_t w[16], const uint8_t *const *data, size_t offset)
{
    for (unsigned group = 0; group < 4; group++) {
        uint32x4_t r0 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(data[0] + offset + 16 * group)));
        uint32x4_t r1 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(data[1] + offset + 16 * group)));
        uint32x4_t r2 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(data[2] + offset + 16 * group)));
        uint32x4_t r3 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(data[3] + offset + 16 * group)));
        uint32x4x2_t low = vtrnq_u32(r0, r1);
        uint32x4x2_t high = vtrnq_u32(r2, r3);

        w[4 * group] = vcombine_u32(vget_low_u32(low.val[0]), vget_low_u32(high.val[0]));
        w[4 * group + 1] = vcombine_u32(vget_low_u32(low.val[1]), vget_low_u32(high.val[1]));
        w[4 * group + 2] = vcombine_u32(vget_high_u32(low.val[0]), vget_high_u32(high.val[0]));
        w[4 * group + 3] = vcombine_u32(vget_high_u32(low.val[1]), vget_high_u32(high.val[1]));
    }
}

FRIT_NATIVE_LANES_SHA1(sha1_lanes, FRIT_NATIVE_NEON)

void frit_native_crypto_arm_neon_sha1_lanes(uint32_t (*states)[5], const uint8_t *const *data, size_t blocks)
{
    sha1_lanes(states, data, blocks);
}
