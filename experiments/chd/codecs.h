/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef FRIT_CHD_PROTOTYPE_CODECS_H
#define FRIT_CHD_PROTOTYPE_CODECS_H

#include <stddef.h>
#include <stdint.h>

enum chd_codec {
    CHD_ZLIB, CHD_ZSTD, CHD_LZMA, CHD_HUFF, CHD_FLAC,
    CHD_CDZL, CHD_CDZS, CHD_CDLZ, CHD_CDFL, CHD_AVHU
};

/* Decode one hunk to exactly output_size bytes. Return zero on success. */
int chd_decode(enum chd_codec codec, const uint8_t *input, size_t size, uint8_t *output, size_t output_size);

/* Encode one hunk. Return the payload length, or zero if it does not fit. */
size_t chd_encode(enum chd_codec codec, const uint8_t *input, size_t size, uint8_t *output, size_t capacity);

/* Read or write headerless FLAC frames with 16-bit samples. */
size_t chd_flac_decode(const uint8_t *input, size_t size, uint8_t *output, size_t output_size,
                       unsigned channels, unsigned rate, unsigned block, int big_endian);
size_t chd_flac_encode(const uint8_t *input, size_t size, uint8_t *output, size_t capacity,
                       unsigned channels, unsigned rate, unsigned block, int big_endian);

/* Read or write a MAME A/V Huffman hunk. */
int chd_av_decode(const uint8_t *input, size_t size, uint8_t *output, size_t output_size);
size_t chd_av_encode(const uint8_t *input, size_t size, uint8_t *output, size_t capacity);

/* Read or write a MAME static Huffman hunk. */
int chd_huff_decode(const uint8_t *input, size_t size, uint8_t *output, size_t output_size);
size_t chd_huff_encode(const uint8_t *input, size_t size, uint8_t *output, size_t capacity);

#endif
