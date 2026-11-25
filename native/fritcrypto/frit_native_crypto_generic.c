/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: MITNFA
 */

#include "frit_native_crypto_generic.h"

/*
 * Lookup tables for AES, built once by frit_native_crypto_generic_init().
 * Each word of encrypt_table and decrypt_table holds a column of the result of
 * one round for a single input byte, with row 0 in its low byte, and table i
 * is table 0 rotated left by 8 * i bits.
 */
static uint32_t encrypt_table[4][256];
static uint32_t decrypt_table[4][256];
static uint8_t sbox[256];
static uint8_t inverse_sbox[256];

static uint8_t times2(uint8_t value)
{
    return (uint8_t)((value << 1) ^ ((value & 0x80) ? 0x1b : 0));
}

static uint8_t multiply(uint8_t a, uint8_t b)
{
    uint8_t result = 0;

    while (b) {
        if (b & 1) {
            result ^= a;
        }
        a = times2(a);
        b >>= 1;
    }
    return result;
}

static uint32_t rotate_left(uint32_t value, unsigned bits)
{
    return bits ? (value << bits) | (value >> (32 - bits)) : value;
}

static uint8_t rotate_byte(uint8_t value, unsigned bits)
{
    return (uint8_t)((value << bits) | (value >> (8 - bits)));
}

void frit_native_crypto_generic_init(void)
{
    uint8_t p = 1;
    uint8_t q = 1;

    /* p runs through the multiplicative group of GF(2^8) while q runs through its inverses. */
    do {
        p = (uint8_t)(p ^ times2(p));
        q = (uint8_t)(q ^ (q << 1));
        q = (uint8_t)(q ^ (q << 2));
        q = (uint8_t)(q ^ (q << 4));
        if (q & 0x80) {
            q ^= 0x09;
        }
        sbox[p] = (uint8_t)(q ^ rotate_byte(q, 1) ^ rotate_byte(q, 2) ^ rotate_byte(q, 3) ^ rotate_byte(q, 4) ^ 0x63);
    } while (p != 1);
    sbox[0] = 0x63;
    for (unsigned i = 0; i < 256; i++) {
        inverse_sbox[sbox[i]] = (uint8_t)i;
    }
    for (unsigned i = 0; i < 256; i++) {
        uint8_t s = sbox[i];
        uint8_t t = inverse_sbox[i];
        uint32_t forward = (uint32_t)multiply(s, 2) | (uint32_t)s << 8 | (uint32_t)s << 16 | (uint32_t)multiply(s, 3) << 24;
        uint32_t backward =
            (uint32_t)multiply(t, 14) | (uint32_t)multiply(t, 9) << 8 | (uint32_t)multiply(t, 13) << 16 | (uint32_t)multiply(t, 11) << 24;
        for (unsigned j = 0; j < 4; j++) {
            encrypt_table[j][i] = rotate_left(forward, 8 * j);
            decrypt_table[j][i] = rotate_left(backward, 8 * j);
        }
    }
}

/* SHA-1, with the rounds unrolled so that the state never has to move between variables. */
#define FRIT_NATIVE_SHA1_SCHEDULE(i) (w[(i) & 15] = rotate_left(w[((i) + 13) & 15] ^ w[((i) + 8) & 15] ^ w[((i) + 2) & 15] ^ w[(i) & 15], 1))
#define FRIT_NATIVE_SHA1_LOADED(i) (w[i])
#define FRIT_NATIVE_SHA1_CHOOSE(b, c, d) ((d) ^ ((b) & ((c) ^ (d))))
#define FRIT_NATIVE_SHA1_PARITY(b, c, d) ((b) ^ (c) ^ (d))
#define FRIT_NATIVE_SHA1_MAJORITY(b, c, d) (((b) & (c)) | ((d) & ((b) | (c))))
#define FRIT_NATIVE_SHA1_ROUND(a, b, c, d, e, f, k, x)                                                                                              \
    do {                                                                                                                                            \
        (e) += rotate_left((a), 5) + f((b), (c), (d)) + (k) + (x);                                                                                  \
        (b) = rotate_left((b), 30);                                                                                                                 \
    } while (0)
#define FRIT_NATIVE_SHA1_ROUNDS5(i, f, k, x)                                                                                                        \
    do {                                                                                                                                            \
        FRIT_NATIVE_SHA1_ROUND(a, b, c, d, e, f, k, x(i));                                                                                          \
        FRIT_NATIVE_SHA1_ROUND(e, a, b, c, d, f, k, x((i) + 1));                                                                                    \
        FRIT_NATIVE_SHA1_ROUND(d, e, a, b, c, f, k, x((i) + 2));                                                                                    \
        FRIT_NATIVE_SHA1_ROUND(c, d, e, a, b, f, k, x((i) + 3));                                                                                    \
        FRIT_NATIVE_SHA1_ROUND(b, c, d, e, a, f, k, x((i) + 4));                                                                                    \
    } while (0)

void frit_native_crypto_generic_sha1_blocks(uint32_t state[5], const uint8_t *data, size_t blocks)
{
    uint32_t a = state[0], b = state[1], c = state[2], d = state[3], e = state[4];
    uint32_t w[16];

    for (; blocks; blocks--, data += 64) {
        uint32_t saved_a = a, saved_b = b, saved_c = c, saved_d = d, saved_e = e;

        for (unsigned i = 0; i < 16; i++) {
            w[i] = frit_native_crypto_load_be32(data + 4 * i);
        }
        FRIT_NATIVE_SHA1_ROUNDS5(0, FRIT_NATIVE_SHA1_CHOOSE, 0x5a827999u, FRIT_NATIVE_SHA1_LOADED);
        FRIT_NATIVE_SHA1_ROUNDS5(5, FRIT_NATIVE_SHA1_CHOOSE, 0x5a827999u, FRIT_NATIVE_SHA1_LOADED);
        FRIT_NATIVE_SHA1_ROUNDS5(10, FRIT_NATIVE_SHA1_CHOOSE, 0x5a827999u, FRIT_NATIVE_SHA1_LOADED);
        FRIT_NATIVE_SHA1_ROUND(a, b, c, d, e, FRIT_NATIVE_SHA1_CHOOSE, 0x5a827999u, w[15]);
        FRIT_NATIVE_SHA1_ROUND(e, a, b, c, d, FRIT_NATIVE_SHA1_CHOOSE, 0x5a827999u, FRIT_NATIVE_SHA1_SCHEDULE(16));
        FRIT_NATIVE_SHA1_ROUND(d, e, a, b, c, FRIT_NATIVE_SHA1_CHOOSE, 0x5a827999u, FRIT_NATIVE_SHA1_SCHEDULE(17));
        FRIT_NATIVE_SHA1_ROUND(c, d, e, a, b, FRIT_NATIVE_SHA1_CHOOSE, 0x5a827999u, FRIT_NATIVE_SHA1_SCHEDULE(18));
        FRIT_NATIVE_SHA1_ROUND(b, c, d, e, a, FRIT_NATIVE_SHA1_CHOOSE, 0x5a827999u, FRIT_NATIVE_SHA1_SCHEDULE(19));
        FRIT_NATIVE_SHA1_ROUNDS5(20, FRIT_NATIVE_SHA1_PARITY, 0x6ed9eba1u, FRIT_NATIVE_SHA1_SCHEDULE);
        FRIT_NATIVE_SHA1_ROUNDS5(25, FRIT_NATIVE_SHA1_PARITY, 0x6ed9eba1u, FRIT_NATIVE_SHA1_SCHEDULE);
        FRIT_NATIVE_SHA1_ROUNDS5(30, FRIT_NATIVE_SHA1_PARITY, 0x6ed9eba1u, FRIT_NATIVE_SHA1_SCHEDULE);
        FRIT_NATIVE_SHA1_ROUNDS5(35, FRIT_NATIVE_SHA1_PARITY, 0x6ed9eba1u, FRIT_NATIVE_SHA1_SCHEDULE);
        FRIT_NATIVE_SHA1_ROUNDS5(40, FRIT_NATIVE_SHA1_MAJORITY, 0x8f1bbcdcu, FRIT_NATIVE_SHA1_SCHEDULE);
        FRIT_NATIVE_SHA1_ROUNDS5(45, FRIT_NATIVE_SHA1_MAJORITY, 0x8f1bbcdcu, FRIT_NATIVE_SHA1_SCHEDULE);
        FRIT_NATIVE_SHA1_ROUNDS5(50, FRIT_NATIVE_SHA1_MAJORITY, 0x8f1bbcdcu, FRIT_NATIVE_SHA1_SCHEDULE);
        FRIT_NATIVE_SHA1_ROUNDS5(55, FRIT_NATIVE_SHA1_MAJORITY, 0x8f1bbcdcu, FRIT_NATIVE_SHA1_SCHEDULE);
        FRIT_NATIVE_SHA1_ROUNDS5(60, FRIT_NATIVE_SHA1_PARITY, 0xca62c1d6u, FRIT_NATIVE_SHA1_SCHEDULE);
        FRIT_NATIVE_SHA1_ROUNDS5(65, FRIT_NATIVE_SHA1_PARITY, 0xca62c1d6u, FRIT_NATIVE_SHA1_SCHEDULE);
        FRIT_NATIVE_SHA1_ROUNDS5(70, FRIT_NATIVE_SHA1_PARITY, 0xca62c1d6u, FRIT_NATIVE_SHA1_SCHEDULE);
        FRIT_NATIVE_SHA1_ROUNDS5(75, FRIT_NATIVE_SHA1_PARITY, 0xca62c1d6u, FRIT_NATIVE_SHA1_SCHEDULE);
        a += saved_a;
        b += saved_b;
        c += saved_c;
        d += saved_d;
        e += saved_e;
    }
    state[0] = a;
    state[1] = b;
    state[2] = c;
    state[3] = d;
    state[4] = e;
}

static uint32_t sub_word(uint32_t word)
{
    return (uint32_t)sbox[word & 0xff] | (uint32_t)sbox[(word >> 8) & 0xff] << 8 | (uint32_t)sbox[(word >> 16) & 0xff] << 16 |
           (uint32_t)sbox[word >> 24] << 24;
}

/* InvMixColumns of a column, which the decryption table yields after undoing its S-box. */
static uint32_t inverse_mix_column(uint32_t word)
{
    return decrypt_table[0][sbox[word & 0xff]] ^ decrypt_table[1][sbox[(word >> 8) & 0xff]] ^ decrypt_table[2][sbox[(word >> 16) & 0xff]] ^
           decrypt_table[3][sbox[word >> 24]];
}

void frit_native_crypto_generic_aes128_expand(frit_native_crypto_aes128_key *key, const uint8_t raw[16])
{
    static const uint8_t round_constants[10] = {0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36};
    uint32_t words[44];

    for (unsigned i = 0; i < 4; i++) {
        words[i] = frit_native_crypto_load_le32(raw + 4 * i);
    }
    for (unsigned i = 4; i < 44; i++) {
        uint32_t word = words[i - 1];
        if (i % 4 == 0) {
            word = sub_word(rotate_left(word, 24)) ^ round_constants[i / 4 - 1];
        }
        words[i] = words[i - 4] ^ word;
    }
    /* The equivalent inverse cipher uses the round keys in reverse order, with InvMixColumns applied to the inner ones. */
    for (unsigned round = 0; round <= 10; round++) {
        for (unsigned column = 0; column < 4; column++) {
            uint32_t word = words[4 * (10 - round) + column];
            frit_native_crypto_store_le32(key->encrypt + 16 * round + 4 * column, words[4 * round + column]);
            frit_native_crypto_store_le32(key->decrypt + 16 * round + 4 * column, round == 0 || round == 10 ? word : inverse_mix_column(word));
        }
    }
}

#define FRIT_NATIVE_BYTE0(x) ((x) & 0xff)
#define FRIT_NATIVE_BYTE1(x) (((x) >> 8) & 0xff)
#define FRIT_NATIVE_BYTE2(x) (((x) >> 16) & 0xff)
#define FRIT_NATIVE_BYTE3(x) ((x) >> 24)

static void encrypt_block(const uint8_t *keys, uint32_t state[4])
{
    uint32_t s0 = state[0] ^ frit_native_crypto_load_le32(keys);
    uint32_t s1 = state[1] ^ frit_native_crypto_load_le32(keys + 4);
    uint32_t s2 = state[2] ^ frit_native_crypto_load_le32(keys + 8);
    uint32_t s3 = state[3] ^ frit_native_crypto_load_le32(keys + 12);

    for (unsigned round = 1; round < 10; round++) {
        const uint8_t *k = keys + 16 * round;
        uint32_t t0 = encrypt_table[0][FRIT_NATIVE_BYTE0(s0)] ^ encrypt_table[1][FRIT_NATIVE_BYTE1(s1)] ^ encrypt_table[2][FRIT_NATIVE_BYTE2(s2)] ^
                      encrypt_table[3][FRIT_NATIVE_BYTE3(s3)] ^ frit_native_crypto_load_le32(k);
        uint32_t t1 = encrypt_table[0][FRIT_NATIVE_BYTE0(s1)] ^ encrypt_table[1][FRIT_NATIVE_BYTE1(s2)] ^ encrypt_table[2][FRIT_NATIVE_BYTE2(s3)] ^
                      encrypt_table[3][FRIT_NATIVE_BYTE3(s0)] ^ frit_native_crypto_load_le32(k + 4);
        uint32_t t2 = encrypt_table[0][FRIT_NATIVE_BYTE0(s2)] ^ encrypt_table[1][FRIT_NATIVE_BYTE1(s3)] ^ encrypt_table[2][FRIT_NATIVE_BYTE2(s0)] ^
                      encrypt_table[3][FRIT_NATIVE_BYTE3(s1)] ^ frit_native_crypto_load_le32(k + 8);
        uint32_t t3 = encrypt_table[0][FRIT_NATIVE_BYTE0(s3)] ^ encrypt_table[1][FRIT_NATIVE_BYTE1(s0)] ^ encrypt_table[2][FRIT_NATIVE_BYTE2(s1)] ^
                      encrypt_table[3][FRIT_NATIVE_BYTE3(s2)] ^ frit_native_crypto_load_le32(k + 12);
        s0 = t0;
        s1 = t1;
        s2 = t2;
        s3 = t3;
    }
    keys += 160;
#define FRIT_NATIVE_AES_LAST(a, b, c, d)                                                                                                            \
    ((uint32_t)sbox[FRIT_NATIVE_BYTE0(a)] | (uint32_t)sbox[FRIT_NATIVE_BYTE1(b)] << 8 | (uint32_t)sbox[FRIT_NATIVE_BYTE2(c)] << 16 |                \
        (uint32_t)sbox[FRIT_NATIVE_BYTE3(d)] << 24)
    state[0] = FRIT_NATIVE_AES_LAST(s0, s1, s2, s3) ^ frit_native_crypto_load_le32(keys);
    state[1] = FRIT_NATIVE_AES_LAST(s1, s2, s3, s0) ^ frit_native_crypto_load_le32(keys + 4);
    state[2] = FRIT_NATIVE_AES_LAST(s2, s3, s0, s1) ^ frit_native_crypto_load_le32(keys + 8);
    state[3] = FRIT_NATIVE_AES_LAST(s3, s0, s1, s2) ^ frit_native_crypto_load_le32(keys + 12);
}

static void decrypt_block(const uint8_t *keys, uint32_t state[4])
{
    uint32_t s0 = state[0] ^ frit_native_crypto_load_le32(keys);
    uint32_t s1 = state[1] ^ frit_native_crypto_load_le32(keys + 4);
    uint32_t s2 = state[2] ^ frit_native_crypto_load_le32(keys + 8);
    uint32_t s3 = state[3] ^ frit_native_crypto_load_le32(keys + 12);

    for (unsigned round = 1; round < 10; round++) {
        const uint8_t *k = keys + 16 * round;
        uint32_t t0 = decrypt_table[0][FRIT_NATIVE_BYTE0(s0)] ^ decrypt_table[1][FRIT_NATIVE_BYTE1(s3)] ^ decrypt_table[2][FRIT_NATIVE_BYTE2(s2)] ^
                      decrypt_table[3][FRIT_NATIVE_BYTE3(s1)] ^ frit_native_crypto_load_le32(k);
        uint32_t t1 = decrypt_table[0][FRIT_NATIVE_BYTE0(s1)] ^ decrypt_table[1][FRIT_NATIVE_BYTE1(s0)] ^ decrypt_table[2][FRIT_NATIVE_BYTE2(s3)] ^
                      decrypt_table[3][FRIT_NATIVE_BYTE3(s2)] ^ frit_native_crypto_load_le32(k + 4);
        uint32_t t2 = decrypt_table[0][FRIT_NATIVE_BYTE0(s2)] ^ decrypt_table[1][FRIT_NATIVE_BYTE1(s1)] ^ decrypt_table[2][FRIT_NATIVE_BYTE2(s0)] ^
                      decrypt_table[3][FRIT_NATIVE_BYTE3(s3)] ^ frit_native_crypto_load_le32(k + 8);
        uint32_t t3 = decrypt_table[0][FRIT_NATIVE_BYTE0(s3)] ^ decrypt_table[1][FRIT_NATIVE_BYTE1(s2)] ^ decrypt_table[2][FRIT_NATIVE_BYTE2(s1)] ^
                      decrypt_table[3][FRIT_NATIVE_BYTE3(s0)] ^ frit_native_crypto_load_le32(k + 12);
        s0 = t0;
        s1 = t1;
        s2 = t2;
        s3 = t3;
    }
    keys += 160;
#define FRIT_NATIVE_AES_INVERSE_LAST(a, b, c, d)                                                                                                    \
    ((uint32_t)inverse_sbox[FRIT_NATIVE_BYTE0(a)] | (uint32_t)inverse_sbox[FRIT_NATIVE_BYTE1(b)] << 8 |                                             \
        (uint32_t)inverse_sbox[FRIT_NATIVE_BYTE2(c)] << 16 | (uint32_t)inverse_sbox[FRIT_NATIVE_BYTE3(d)] << 24)
    state[0] = FRIT_NATIVE_AES_INVERSE_LAST(s0, s3, s2, s1) ^ frit_native_crypto_load_le32(keys);
    state[1] = FRIT_NATIVE_AES_INVERSE_LAST(s1, s0, s3, s2) ^ frit_native_crypto_load_le32(keys + 4);
    state[2] = FRIT_NATIVE_AES_INVERSE_LAST(s2, s1, s0, s3) ^ frit_native_crypto_load_le32(keys + 8);
    state[3] = FRIT_NATIVE_AES_INVERSE_LAST(s3, s2, s1, s0) ^ frit_native_crypto_load_le32(keys + 12);
}

void frit_native_crypto_generic_aes128_cbc_encrypt(
    const frit_native_crypto_aes128_key *key, uint8_t iv[16], const uint8_t *in, uint8_t *out, size_t blocks)
{
    uint32_t state[4];

    for (unsigned j = 0; j < 4; j++) {
        state[j] = frit_native_crypto_load_le32(iv + 4 * j);
    }
    for (; blocks; blocks--, in += 16, out += 16) {
        for (unsigned j = 0; j < 4; j++) {
            state[j] ^= frit_native_crypto_load_le32(in + 4 * j);
        }
        encrypt_block(key->encrypt, state);
        for (unsigned j = 0; j < 4; j++) {
            frit_native_crypto_store_le32(out + 4 * j, state[j]);
        }
    }
    for (unsigned j = 0; j < 4; j++) {
        frit_native_crypto_store_le32(iv + 4 * j, state[j]);
    }
}

void frit_native_crypto_generic_aes128_cbc_decrypt(
    const frit_native_crypto_aes128_key *key, uint8_t iv[16], const uint8_t *in, uint8_t *out, size_t blocks)
{
    uint32_t previous[4];

    for (unsigned j = 0; j < 4; j++) {
        previous[j] = frit_native_crypto_load_le32(iv + 4 * j);
    }
    for (; blocks; blocks--, in += 16, out += 16) {
        uint32_t cipher[4];
        uint32_t state[4];

        for (unsigned j = 0; j < 4; j++) {
            cipher[j] = state[j] = frit_native_crypto_load_le32(in + 4 * j);
        }
        decrypt_block(key->decrypt, state);
        for (unsigned j = 0; j < 4; j++) {
            frit_native_crypto_store_le32(out + 4 * j, state[j] ^ previous[j]);
            previous[j] = cipher[j];
        }
    }
    for (unsigned j = 0; j < 4; j++) {
        frit_native_crypto_store_le32(iv + 4 * j, previous[j]);
    }
}
