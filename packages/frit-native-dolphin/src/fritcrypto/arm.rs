// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: MITNFA

use std::arch::aarch64::*;

use super::lanes::sha_lanes;

#[target_feature(enable = "aes")]
pub unsafe fn encrypt(keys: &[[u32; 4]; 11], iv: &[u8; 16], input: &[u8], output: &mut [u8]) {
    // SAFETY: all loads and stores operate on 16-byte arrays.
    unsafe {
        let keys = keys.each_ref().map(|key| vld1q_u8(key.as_ptr().cast()));
        let mut state = vld1q_u8(iv.as_ptr());
        for (input, output) in input
            .as_chunks::<16>()
            .0
            .iter()
            .zip(output.as_chunks_mut::<16>().0)
        {
            state = veorq_u8(state, vld1q_u8(input.as_ptr()));
            // AESE adds its round key before the S-box.
            for key in &keys[..9] {
                state = vaesmcq_u8(vaeseq_u8(state, *key));
            }
            state = veorq_u8(vaeseq_u8(state, keys[9]), keys[10]);
            vst1q_u8(output.as_mut_ptr(), state);
        }
    }
}

#[target_feature(enable = "aes")]
pub unsafe fn decrypt(keys: &[[u32; 4]; 11], iv: &[u8; 16], input: &[u8], output: &mut [u8]) {
    const PARALLEL: usize = 8;
    // SAFETY: all loads and stores operate on 16-byte arrays.
    unsafe {
        let keys = keys.each_ref().map(|key| vld1q_u8(key.as_ptr().cast()));
        let mut previous = vld1q_u8(iv.as_ptr());
        let (batches, tail) = input.as_chunks::<{ 16 * PARALLEL }>();
        let (out_batches, out_tail) = output.as_chunks_mut::<{ 16 * PARALLEL }>();
        for (batch, out) in batches.iter().zip(out_batches) {
            let cipher: [uint8x16_t; PARALLEL] =
                std::array::from_fn(|j| vld1q_u8(batch.as_ptr().add(16 * j)));
            let mut states = cipher;
            for key in &keys[..9] {
                for block in &mut states {
                    *block = vaesimcq_u8(vaesdq_u8(*block, *key));
                }
            }
            for (j, state) in states.into_iter().enumerate() {
                let result = veorq_u8(veorq_u8(vaesdq_u8(state, keys[9]), keys[10]), previous);
                vst1q_u8(out.as_mut_ptr().add(16 * j), result);
                previous = cipher[j];
            }
        }
        for (input, output) in tail
            .as_chunks::<16>()
            .0
            .iter()
            .zip(out_tail.as_chunks_mut::<16>().0)
        {
            let cipher = vld1q_u8(input.as_ptr());
            let mut state = cipher;
            for key in &keys[..9] {
                state = vaesimcq_u8(vaesdq_u8(state, *key));
            }
            let result = veorq_u8(veorq_u8(vaesdq_u8(state, keys[9]), keys[10]), previous);
            vst1q_u8(output.as_mut_ptr(), result);
            previous = cipher;
        }
    }
}

#[target_feature(enable = "sha2")]
pub unsafe fn sha1_blocks(state: &mut [u32; 5], data: &[u8]) {
    // SAFETY: loads and stores use the first 16 bytes of the state or a 16-byte part of a block.
    unsafe {
        let mut abcd = vld1q_u32(state.as_ptr());
        let mut e = state[4];
        for block in data.as_chunks::<64>().0 {
            let (saved_abcd, saved_e) = (abcd, e);
            let mut messages: [uint32x4_t; 4] = std::array::from_fn(|i| {
                vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(block.as_ptr().add(16 * i))))
            });
            macro_rules! step {
                ($group:literal, $op:ident, $k:literal) => {{
                    const LANE: usize = $group % 4;
                    if $group >= 4 {
                        messages[LANE] = vsha1su1q_u32(
                            vsha1su0q_u32(
                                messages[LANE],
                                messages[(LANE + 1) % 4],
                                messages[(LANE + 2) % 4],
                            ),
                            messages[(LANE + 3) % 4],
                        );
                    }
                    let next = vsha1h_u32(vgetq_lane_u32::<0>(abcd));
                    abcd = $op(abcd, e, vaddq_u32(messages[LANE], vdupq_n_u32($k)));
                    e = next;
                }};
            }
            step!(0, vsha1cq_u32, 0x5a82_7999);
            step!(1, vsha1cq_u32, 0x5a82_7999);
            step!(2, vsha1cq_u32, 0x5a82_7999);
            step!(3, vsha1cq_u32, 0x5a82_7999);
            step!(4, vsha1cq_u32, 0x5a82_7999);
            step!(5, vsha1pq_u32, 0x6ed9_eba1);
            step!(6, vsha1pq_u32, 0x6ed9_eba1);
            step!(7, vsha1pq_u32, 0x6ed9_eba1);
            step!(8, vsha1pq_u32, 0x6ed9_eba1);
            step!(9, vsha1pq_u32, 0x6ed9_eba1);
            step!(10, vsha1mq_u32, 0x8f1b_bcdc);
            step!(11, vsha1mq_u32, 0x8f1b_bcdc);
            step!(12, vsha1mq_u32, 0x8f1b_bcdc);
            step!(13, vsha1mq_u32, 0x8f1b_bcdc);
            step!(14, vsha1mq_u32, 0x8f1b_bcdc);
            step!(15, vsha1pq_u32, 0xca62_c1d6);
            step!(16, vsha1pq_u32, 0xca62_c1d6);
            step!(17, vsha1pq_u32, 0xca62_c1d6);
            step!(18, vsha1pq_u32, 0xca62_c1d6);
            step!(19, vsha1pq_u32, 0xca62_c1d6);
            abcd = vaddq_u32(abcd, saved_abcd);
            e = e.wrapping_add(saved_e);
        }
        vst1q_u32(state.as_mut_ptr(), abcd);
        state[4] = e;
    }
}

#[target_feature(enable = "neon")]
unsafe fn load_neon(data: [&[u8]; 4], offset: usize) -> [uint32x4_t; 16] {
    let mut words = [vdupq_n_u32(0); 16];
    for (group, out) in words.as_chunks_mut::<4>().0.iter_mut().enumerate() {
        // SAFETY: the caller supplies 64 available bytes at offset in each lane.
        let [r0, r1, r2, r3] = data.map(|lane| unsafe {
            vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(lane.as_ptr().add(offset + 16 * group))))
        });
        let uint32x4x2_t(low0, low1) = vtrnq_u32(r0, r1);
        let uint32x4x2_t(high0, high1) = vtrnq_u32(r2, r3);
        *out = [
            vcombine_u32(vget_low_u32(low0), vget_low_u32(high0)),
            vcombine_u32(vget_low_u32(low1), vget_low_u32(high1)),
            vcombine_u32(vget_high_u32(low0), vget_high_u32(high0)),
            vcombine_u32(vget_high_u32(low1), vget_high_u32(high1)),
        ];
    }
    words
}

sha_lanes!(
    sha1_neon,
    "neon",
    4,
    uint32x4_t,
    load_neon,
    vld1q_u32,
    vst1q_u32,
    vdupq_n_u32,
    vaddq_u32,
    veorq_u32,
    vandq_u32,
    vorrq_u32,
    vshlq_n_u32,
    vshrq_n_u32
);
