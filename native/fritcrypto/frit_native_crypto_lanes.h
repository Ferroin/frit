/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

/*
 * SHA-1 of several messages at once, one in each lane of a vector of 32-bit
 * words, for implementations using vector instructions.
 *
 * FRIT_NATIVE_LANES_SHA1(name, ops) defines a static function `name` of type
 * frit_native_crypto_sha1_lanes, using the vector type and operations named
 * by the prefix `ops`, which MUST NOT itself be a macro. For a prefix P, the
 * source defines these macros first:
 *
 * P_LANES                the number of lanes;
 * P_VECTOR               the vector type;
 * P_ADD(a, b), P_XOR(a, b), P_AND(a, b), P_OR(a, b)
 *                        the operations on each lane;
 * P_ROTATE(a, n)         rotation of each lane left by a constant;
 * P_SPLAT(x)             a vector with every lane set to x;
 * P_LOAD(p), P_STORE(p, a)
 *                        loads and stores of P_LANES words from and to a
 *                        uint32_t array aligned to 32 bytes;
 * P_LOAD_WORDS(w, data, offset)
 *                        sets w[0] to w[15] to the big endian words of the
 *                        64-byte block at data[lane] + offset in each lane.
 */

#ifndef FRIT_NATIVE_CRYPTO_LANES_H
#define FRIT_NATIVE_CRYPTO_LANES_H

#include "frit_native_crypto_backend.h"

#define FRIT_NATIVE_LANES_CHOOSE(o, b, c, d) o##_XOR((d), o##_AND((b), o##_XOR((c), (d))))
#define FRIT_NATIVE_LANES_PARITY(o, b, c, d) o##_XOR(o##_XOR((b), (c)), (d))
#define FRIT_NATIVE_LANES_MAJORITY(o, b, c, d) o##_OR(o##_AND((b), (c)), o##_AND((d), o##_OR((b), (c))))
#define FRIT_NATIVE_LANES_SCHEDULE(o, i)                                                                                                            \
    (w[(i) & 15] = o##_ROTATE(o##_XOR(o##_XOR(w[((i) + 13) & 15], w[((i) + 8) & 15]), o##_XOR(w[((i) + 2) & 15], w[(i) & 15])), 1))
#define FRIT_NATIVE_LANES_LOADED(o, i) (w[i])
#define FRIT_NATIVE_LANES_ROUND(o, a, b, c, d, e, f, k, x)                                                                                          \
    do {                                                                                                                                            \
        (e) = o##_ADD(o##_ADD((e), o##_ROTATE((a), 5)), o##_ADD(f(o, (b), (c), (d)), o##_ADD((k), (x))));                                           \
        (b) = o##_ROTATE((b), 30);                                                                                                                  \
    } while (0)
#define FRIT_NATIVE_LANES_ROUNDS5(o, i, f, k, x)                                                                                                    \
    do {                                                                                                                                            \
        FRIT_NATIVE_LANES_ROUND(o, a, b, c, d, e, f, k, x(o, i));                                                                                   \
        FRIT_NATIVE_LANES_ROUND(o, e, a, b, c, d, f, k, x(o, (i) + 1));                                                                             \
        FRIT_NATIVE_LANES_ROUND(o, d, e, a, b, c, f, k, x(o, (i) + 2));                                                                             \
        FRIT_NATIVE_LANES_ROUND(o, c, d, e, a, b, f, k, x(o, (i) + 3));                                                                             \
        FRIT_NATIVE_LANES_ROUND(o, b, c, d, e, a, f, k, x(o, (i) + 4));                                                                             \
    } while (0)

#define FRIT_NATIVE_LANES_SHA1(name, o)                                                                                                             \
    static void name(uint32_t (*states)[5], const uint8_t *const *data, size_t blocks)                                                              \
    {                                                                                                                                               \
        _Alignas(32) uint32_t words[o##_LANES];                                                                                                     \
        o##_VECTOR state[5];                                                                                                                        \
        o##_VECTOR w[16];                                                                                                                           \
                                                                                                                                                    \
        for (unsigned i = 0; i < 5; i++) {                                                                                                          \
            for (unsigned lane = 0; lane < o##_LANES; lane++) {                                                                                     \
                words[lane] = states[lane][i];                                                                                                      \
            }                                                                                                                                       \
            state[i] = o##_LOAD(words);                                                                                                             \
        }                                                                                                                                           \
        for (size_t block = 0; block < blocks; block++) {                                                                                           \
            const o##_VECTOR k1 = o##_SPLAT(0x5a827999u);                                                                                           \
            const o##_VECTOR k2 = o##_SPLAT(0x6ed9eba1u);                                                                                           \
            const o##_VECTOR k3 = o##_SPLAT(0x8f1bbcdcu);                                                                                           \
            const o##_VECTOR k4 = o##_SPLAT(0xca62c1d6u);                                                                                           \
            o##_VECTOR a = state[0], b = state[1], c = state[2], d = state[3], e = state[4];                                                        \
                                                                                                                                                    \
            o##_LOAD_WORDS(w, data, block * 64);                                                                                                    \
            FRIT_NATIVE_LANES_ROUNDS5(o, 0, FRIT_NATIVE_LANES_CHOOSE, k1, FRIT_NATIVE_LANES_LOADED);                                                \
            FRIT_NATIVE_LANES_ROUNDS5(o, 5, FRIT_NATIVE_LANES_CHOOSE, k1, FRIT_NATIVE_LANES_LOADED);                                                \
            FRIT_NATIVE_LANES_ROUNDS5(o, 10, FRIT_NATIVE_LANES_CHOOSE, k1, FRIT_NATIVE_LANES_LOADED);                                               \
            FRIT_NATIVE_LANES_ROUND(o, a, b, c, d, e, FRIT_NATIVE_LANES_CHOOSE, k1, w[15]);                                                         \
            FRIT_NATIVE_LANES_ROUND(o, e, a, b, c, d, FRIT_NATIVE_LANES_CHOOSE, k1, FRIT_NATIVE_LANES_SCHEDULE(o, 16));                             \
            FRIT_NATIVE_LANES_ROUND(o, d, e, a, b, c, FRIT_NATIVE_LANES_CHOOSE, k1, FRIT_NATIVE_LANES_SCHEDULE(o, 17));                             \
            FRIT_NATIVE_LANES_ROUND(o, c, d, e, a, b, FRIT_NATIVE_LANES_CHOOSE, k1, FRIT_NATIVE_LANES_SCHEDULE(o, 18));                             \
            FRIT_NATIVE_LANES_ROUND(o, b, c, d, e, a, FRIT_NATIVE_LANES_CHOOSE, k1, FRIT_NATIVE_LANES_SCHEDULE(o, 19));                             \
            FRIT_NATIVE_LANES_ROUNDS5(o, 20, FRIT_NATIVE_LANES_PARITY, k2, FRIT_NATIVE_LANES_SCHEDULE);                                             \
            FRIT_NATIVE_LANES_ROUNDS5(o, 25, FRIT_NATIVE_LANES_PARITY, k2, FRIT_NATIVE_LANES_SCHEDULE);                                             \
            FRIT_NATIVE_LANES_ROUNDS5(o, 30, FRIT_NATIVE_LANES_PARITY, k2, FRIT_NATIVE_LANES_SCHEDULE);                                             \
            FRIT_NATIVE_LANES_ROUNDS5(o, 35, FRIT_NATIVE_LANES_PARITY, k2, FRIT_NATIVE_LANES_SCHEDULE);                                             \
            FRIT_NATIVE_LANES_ROUNDS5(o, 40, FRIT_NATIVE_LANES_MAJORITY, k3, FRIT_NATIVE_LANES_SCHEDULE);                                           \
            FRIT_NATIVE_LANES_ROUNDS5(o, 45, FRIT_NATIVE_LANES_MAJORITY, k3, FRIT_NATIVE_LANES_SCHEDULE);                                           \
            FRIT_NATIVE_LANES_ROUNDS5(o, 50, FRIT_NATIVE_LANES_MAJORITY, k3, FRIT_NATIVE_LANES_SCHEDULE);                                           \
            FRIT_NATIVE_LANES_ROUNDS5(o, 55, FRIT_NATIVE_LANES_MAJORITY, k3, FRIT_NATIVE_LANES_SCHEDULE);                                           \
            FRIT_NATIVE_LANES_ROUNDS5(o, 60, FRIT_NATIVE_LANES_PARITY, k4, FRIT_NATIVE_LANES_SCHEDULE);                                             \
            FRIT_NATIVE_LANES_ROUNDS5(o, 65, FRIT_NATIVE_LANES_PARITY, k4, FRIT_NATIVE_LANES_SCHEDULE);                                             \
            FRIT_NATIVE_LANES_ROUNDS5(o, 70, FRIT_NATIVE_LANES_PARITY, k4, FRIT_NATIVE_LANES_SCHEDULE);                                             \
            FRIT_NATIVE_LANES_ROUNDS5(o, 75, FRIT_NATIVE_LANES_PARITY, k4, FRIT_NATIVE_LANES_SCHEDULE);                                             \
            state[0] = o##_ADD(state[0], a);                                                                                                        \
            state[1] = o##_ADD(state[1], b);                                                                                                        \
            state[2] = o##_ADD(state[2], c);                                                                                                        \
            state[3] = o##_ADD(state[3], d);                                                                                                        \
            state[4] = o##_ADD(state[4], e);                                                                                                        \
        }                                                                                                                                           \
        for (unsigned i = 0; i < 5; i++) {                                                                                                          \
            o##_STORE(words, state[i]);                                                                                                             \
            for (unsigned lane = 0; lane < o##_LANES; lane++) {                                                                                     \
                states[lane][i] = words[lane];                                                                                                      \
            }                                                                                                                                       \
        }                                                                                                                                           \
    }

#endif
