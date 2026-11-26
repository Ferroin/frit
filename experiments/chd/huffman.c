/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "codecs.h"

#include <stdlib.h>
#include <string.h>

enum { SYMBOLS = 272, MAX_BITS = 16, AUDIO_CHANNELS = 16 };

struct bits {
    const uint8_t *input;
    uint8_t *output;
    size_t length;
    size_t position;
    int failed;
};

struct tree {
    uint8_t lengths[SYMBOLS];
    uint16_t codes[SYMBOLS];
    uint16_t *lookup;
    unsigned size;
    unsigned max;
};

static unsigned peek(const struct bits *bits, unsigned width)
{
    size_t offset = bits->position / 8;
    unsigned value = 0;
    for (unsigned i = 0; i < 3; ++i) {
        value = (value << 8) | (offset + i < bits->length ? bits->input[offset + i] : 0);
    }
    return (value >> (24 - (unsigned)(bits->position % 8) - width)) & ((1u << width) - 1);
}

static void advance(struct bits *bits, unsigned width)
{
    bits->position += width;
    if ((bits->position + 7) / 8 > bits->length) {
        bits->failed = 1;
    }
}

static unsigned read_bits(struct bits *bits, unsigned width)
{
    unsigned value = peek(bits, width);
    advance(bits, width);
    return value;
}

static void write_bits(struct bits *bits, unsigned value, unsigned width)
{
    if ((bits->position + width + 7) / 8 > bits->length) {
        bits->failed = 1;
        return;
    }
    while (width != 0) {
        size_t offset = bits->position / 8;
        unsigned shift = (unsigned)(bits->position % 8);
        unsigned count = 8 - shift < width ? 8 - shift : width;
        unsigned part = (value >> (width - count)) & ((1u << count) - 1);
        if (shift == 0) {
            bits->output[offset] = 0;
        }
        bits->output[offset] |= (uint8_t)(part << (8 - shift - count));
        bits->position += count;
        width -= count;
    }
}

static int canonical(struct tree *tree)
{
    unsigned lengths[MAX_BITS + 1] = { 0 };
    for (unsigned i = 0; i < tree->size; ++i) {
        if (tree->lengths[i] > tree->max) {
            return -1;
        }
        ++lengths[tree->lengths[i]];
    }
    unsigned start = 0;
    for (unsigned length = tree->max; length > 0; --length) {
        unsigned end = start + lengths[length];
        if (end > (1u << length) || (length != 1 && end % 2 != 0)) {
            return -1;
        }
        lengths[length] = start;
        start = end / 2;
    }
    for (unsigned i = 0; i < tree->size; ++i) {
        unsigned length = tree->lengths[i];
        if (length != 0) {
            tree->codes[i] = (uint16_t)lengths[length]++;
        }
    }
    return lengths[0] == tree->size ? -1 : 0;
}

static int build_lookup(struct tree *tree)
{
    if (canonical(tree)) {
        return -1;
    }
    tree->lookup = calloc((size_t)1 << tree->max, sizeof(*tree->lookup));
    if (tree->lookup == NULL) {
        return -1;
    }
    for (unsigned i = 0; i < tree->size; ++i) {
        unsigned length = tree->lengths[i];
        if (length == 0) {
            continue;
        }
        unsigned count = 1u << (tree->max - length);
        unsigned start = (unsigned)tree->codes[i] * count;
        for (unsigned j = 0; j < count; ++j) {
            tree->lookup[start + j] = (uint16_t)((i << 5) | length);
        }
    }
    return 0;
}

static unsigned read_symbol(struct bits *bits, const struct tree *tree)
{
    unsigned entry = tree->lookup[peek(bits, tree->max)];
    if (entry == 0) {
        bits->failed = 1;
    }
    advance(bits, entry & 31);
    return entry >> 5;
}

static void write_symbol(struct bits *bits, const struct tree *tree, unsigned symbol)
{
    write_bits(bits, tree->codes[symbol], tree->lengths[symbol]);
}

/* MAME's RLE tree representation escapes a literal one and runs of three or more. */
static int read_rle_tree(struct bits *bits, struct tree *tree)
{
    for (unsigned i = 0; i < tree->size;) {
        unsigned length = read_bits(bits, 5);
        unsigned count = 1;
        if (length == 1) {
            length = read_bits(bits, 5);
            if (length != 1) {
                count = read_bits(bits, 5) + 3;
            }
        }
        if (bits->failed || count > tree->size - i) {
            return -1;
        }
        memset(tree->lengths + i, (int)length, count);
        i += count;
    }
    advance(bits, (unsigned)(-(unsigned)bits->position & 7));
    return bits->failed ? -1 : build_lookup(tree);
}

static void write_rle_tree(struct bits *bits, const struct tree *tree)
{
    for (unsigned i = 0; i < tree->size;) {
        unsigned length = tree->lengths[i];
        unsigned run = 1;
        while (run < 34 && i + run < tree->size && tree->lengths[i + run] == length) {
            ++run;
        }
        if (length != 1 && run >= 3) {
            write_bits(bits, 1, 5);
            write_bits(bits, length, 5);
            write_bits(bits, run - 3, 5);
        } else {
            for (unsigned j = 0; j < run; ++j) {
                write_bits(bits, length, 5);
                if (length == 1) {
                    write_bits(bits, 1, 5);
                }
            }
        }
        i += run;
    }
    write_bits(bits, 0, (unsigned)(-(unsigned)bits->position & 7));
}

static int read_huff_tree(struct bits *bits, struct tree *tree)
{
    struct tree small = { .size = 24, .max = 6 };
    small.lengths[0] = (uint8_t)read_bits(bits, 3);
    unsigned start = read_bits(bits, 3) + 1;
    for (unsigned i = start; i < small.size; ++i) {
        unsigned length = read_bits(bits, 3);
        if (length == 7) {
            break;
        }
        small.lengths[i] = (uint8_t)length;
    }
    if (bits->failed || build_lookup(&small)) {
        return -1;
    }
    unsigned length = 0;
    for (unsigned i = 0; i < tree->size && !bits->failed;) {
        unsigned value = read_symbol(bits, &small);
        unsigned count = 1;
        if (value != 0) {
            length = value - 1;
        } else {
            count = read_bits(bits, 3) + 2;
            if (count == 9) {
                count += read_bits(bits, 8);
            }
        }
        if (count > tree->size - i) {
            bits->failed = 1;
            break;
        }
        memset(tree->lengths + i, (int)length, count);
        i += count;
    }
    free(small.lookup);
    return bits->failed ? -1 : build_lookup(tree);
}

static void write_huff_tree(struct bits *bits, const struct tree *tree)
{
    struct tree small = { .size = 24, .max = 6 };
    /* Fixed complete secondary tree. The primary tree adapts to the hunk. */
    memset(small.lengths, 4, 8);
    memset(small.lengths + 8, 5, 16);
    if (canonical(&small)) {
        bits->failed = 1;
        return;
    }
    write_bits(bits, small.lengths[0], 3);
    write_bits(bits, 0, 3);
    for (unsigned i = 1; i < small.size; ++i) {
        write_bits(bits, small.lengths[i], 3);
    }
    unsigned last = 0;
    for (unsigned i = 0; i < tree->size;) {
        unsigned length = tree->lengths[i];
        unsigned run = 0;
        while (i + run < tree->size && tree->lengths[i + run] == last) {
            ++run;
        }
        if (run >= 2) {
            write_symbol(bits, &small, 0);
            write_bits(bits, run >= 9 ? 7 : run - 2, 3);
            if (run >= 9) {
                write_bits(bits, run - 9, 8);
            }
            i += run;
        } else {
            write_symbol(bits, &small, length + 1);
            last = length;
            ++i;
        }
    }
}

static void heap_push(unsigned *heap, unsigned *length, const size_t *weights, unsigned node)
{
    unsigned i = (*length)++;
    while (i != 0 && weights[heap[(i - 1) / 2]] > weights[node]) {
        heap[i] = heap[(i - 1) / 2];
        i = (i - 1) / 2;
    }
    heap[i] = node;
}

static unsigned heap_pop(unsigned *heap, unsigned *length, const size_t *weights)
{
    unsigned result = heap[0];
    unsigned replacement = heap[--*length];
    unsigned i = 0;
    while (2 * i + 1 < *length) {
        unsigned child = 2 * i + 1;
        if (child + 1 < *length && weights[heap[child + 1]] < weights[heap[child]]) {
            ++child;
        }
        if (weights[replacement] <= weights[heap[child]]) {
            break;
        }
        heap[i] = heap[child];
        i = child;
    }
    heap[i] = replacement;
    return result;
}

static int build_encoder(struct tree *tree, const size_t *histogram)
{
    for (unsigned shift = 0; shift < sizeof(size_t) * 8; ++shift) {
        size_t weights[2 * SYMBOLS] = { 0 };
        unsigned parents[2 * SYMBOLS] = { 0 };
        unsigned heap[SYMBOLS];
        unsigned length = 0;
        for (unsigned i = 0; i < tree->size; ++i) {
            if (histogram[i] != 0) {
                weights[i] = ((histogram[i] - 1) >> shift) + 1;
                heap_push(heap, &length, weights, i);
            }
        }
        if (length == 0) {
            tree->lengths[0] = 1;
            return canonical(tree);
        }
        unsigned next = tree->size;
        while (length > 1) {
            unsigned a = heap_pop(heap, &length, weights);
            unsigned b = heap_pop(heap, &length, weights);
            weights[next] = weights[a] + weights[b];
            parents[a] = parents[b] = next;
            heap_push(heap, &length, weights, next++);
        }
        unsigned longest = 0;
        for (unsigned i = 0; i < tree->size; ++i) {
            unsigned depth = 0;
            for (unsigned node = parents[i]; node != 0; node = parents[node]) {
                ++depth;
            }
            tree->lengths[i] = histogram[i] == 0 ? 0 : (uint8_t)(depth == 0 ? 1 : depth);
            if (depth > longest) {
                longest = depth;
            }
        }
        if (longest <= tree->max) {
            return canonical(tree);
        }
    }
    return -1;
}

int chd_huff_decode(const uint8_t *input, size_t size, uint8_t *output, size_t output_size)
{
    struct bits bits = { .input = input, .length = size };
    struct tree tree = { .size = 256, .max = MAX_BITS };
    if (read_huff_tree(&bits, &tree)) {
        return -1;
    }
    for (size_t i = 0; i < output_size && !bits.failed; ++i) {
        output[i] = (uint8_t)read_symbol(&bits, &tree);
    }
    free(tree.lookup);
    return bits.failed ? -1 : 0;
}

size_t chd_huff_encode(const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    size_t histogram[SYMBOLS] = { 0 };
    for (size_t i = 0; i < size; ++i) {
        ++histogram[input[i]];
    }
    struct tree tree = { .size = 256, .max = MAX_BITS };
    if (build_encoder(&tree, histogram)) {
        return 0;
    }
    struct bits bits = { .output = output, .length = capacity };
    write_huff_tree(&bits, &tree);
    for (size_t i = 0; i < size && !bits.failed; ++i) {
        write_symbol(&bits, &tree, input[i]);
    }
    return bits.failed ? 0 : (bits.position + 7) / 8;
}

static unsigned be16(const uint8_t *input)
{
    return (unsigned)input[0] << 8 | input[1];
}

static void put16(uint8_t *output, unsigned value)
{
    output[0] = (uint8_t)(value >> 8);
    output[1] = (uint8_t)value;
}

static int decode_audio(const uint8_t *input, size_t size, const uint8_t *lengths, unsigned tree_size,
                        unsigned channels, unsigned samples, uint8_t *output, size_t *consumed)
{
    struct tree high = { .size = 256, .max = MAX_BITS };
    struct tree low = { .size = 256, .max = MAX_BITS };
    size_t offset = 0;
    int result = -1;
    if (tree_size != 0 && tree_size != 0xffff) {
        if (tree_size > size) {
            goto done;
        }
        struct bits trees = { .input = input, .length = tree_size };
        if (read_rle_tree(&trees, &high) || read_rle_tree(&trees, &low) || trees.position / 8 != tree_size) {
            goto done;
        }
        offset = tree_size;
    }
    for (unsigned channel = 0; channel < channels; ++channel) {
        unsigned length = be16(lengths + 2 * channel);
        if (length > size - offset) {
            goto done;
        }
        const uint8_t *payload = input + offset;
        if (tree_size == 0xffff) {
            if (samples != 0 && chd_flac_decode(payload, length, output, 2 * samples, 1, 48000, samples, 1) == 0) {
                goto done;
            }
        } else {
            struct bits bits = { .input = payload, .length = length };
            unsigned value = 0;
            if (tree_size == 0 && length < 2 * samples) {
                goto done;
            }
            for (unsigned i = 0; i < samples; ++i) {
                unsigned delta;
                if (tree_size == 0) {
                    delta = be16(payload + 2 * i);
                } else {
                    delta = read_symbol(&bits, &high) << 8;
                    delta |= read_symbol(&bits, &low);
                }
                value = (value + delta) & 0xffff;
                put16(output + 2 * i, value);
            }
            if (bits.failed) {
                goto done;
            }
        }
        offset += length;
        output += 2 * samples;
    }
    *consumed = offset;
    result = 0;
done:
    free(high.lookup);
    free(low.lookup);
    return result;
}

static unsigned channel_at(size_t byte)
{
    static const unsigned channels[] = { 0, 1, 0, 2 };
    return channels[byte % 4];
}

static int decode_video(const uint8_t *input, size_t size, uint8_t *output, size_t stride, unsigned height)
{
    if (size == 0 || (input[0] & 0x80) == 0) {
        return -1;
    }
    struct bits bits = { .input = input + 1, .length = size - 1 };
    struct tree trees[3] = { 0 };
    uint8_t values[3] = { 0 };
    int result = -1;
    for (unsigned i = 0; i < 3; ++i) {
        trees[i].size = SYMBOLS;
        trees[i].max = MAX_BITS;
        if (read_rle_tree(&bits, &trees[i])) {
            goto done;
        }
    }
    for (unsigned row = 0; row < height && !bits.failed; ++row) {
        unsigned runs[3] = { 0 };
        for (size_t i = 0; i < stride; ++i) {
            unsigned channel = channel_at(i);
            if (runs[channel] != 0) {
                --runs[channel];
            } else {
                unsigned delta = read_symbol(&bits, &trees[channel]);
                if (delta < 256) {
                    values[channel] = (uint8_t)(values[channel] + delta);
                } else {
                    runs[channel] = (delta < 264 ? 8 + delta - 256 : 16u << (delta - 264)) - 1;
                }
            }
            output[i] = values[channel];
        }
        output += stride;
    }
    result = bits.failed || (bits.position + 7) / 8 != size - 1 ? -1 : 0;
done:
    for (unsigned i = 0; i < 3; ++i) {
        free(trees[i].lookup);
    }
    return result;
}

int chd_av_decode(const uint8_t *input, size_t size, uint8_t *output, size_t output_size)
{
    if (size < 10 || output_size < 12) {
        return -1;
    }
    unsigned meta = input[0], channels = input[1], samples = be16(input + 2);
    unsigned width = be16(input + 4), height = be16(input + 6);
    size_t header = 10 + 2 * channels;
    size_t audio_bytes = 2 * (size_t)channels * samples;
    size_t stride = 2 * (size_t)width;
    size_t payload = 12 + meta + audio_bytes;
    if (channels > AUDIO_CHANNELS || header + meta > size || payload > output_size
        || width % 2 != 0 || (height != 0 && stride > (output_size - payload) / height)) {
        return -1;
    }
    memcpy(output, "chav", 4);
    memcpy(output + 4, input, 8);
    memcpy(output + 12, input + header, meta);
    size_t offset = header + meta;
    size_t consumed = 0;
    if (decode_audio(input + offset, size - offset, input + 10, be16(input + 8),
                     channels, samples, output + 12 + meta, &consumed)) {
        return -1;
    }
    offset += consumed;
    if (width != 0 && height != 0 && decode_video(input + offset, size - offset, output + payload, stride, height)) {
        return -1;
    }
    size_t used = payload + stride * height;
    memset(output + used, 0, output_size - used);
    return 0;
}

static size_t encode_video(const uint8_t *input, size_t length, uint8_t *output, size_t capacity)
{
    if (capacity == 0) {
        return 0;
    }
    size_t histogram[3][SYMBOLS] = { { 0 } };
    uint8_t previous[3] = { 0 };
    for (size_t i = 0; i < length; ++i) {
        unsigned channel = channel_at(i);
        uint8_t delta = (uint8_t)(input[i] - previous[channel]);
        previous[channel] = input[i];
        ++histogram[channel][delta];
    }
    struct bits bits = { .output = output, .length = capacity };
    struct tree trees[3] = { 0 };
    write_bits(&bits, 0x80, 8);
    for (unsigned i = 0; i < 3; ++i) {
        trees[i].size = SYMBOLS;
        trees[i].max = MAX_BITS;
        if (build_encoder(&trees[i], histogram[i])) {
            return 0;
        }
        write_rle_tree(&bits, &trees[i]);
        previous[i] = 0;
    }
    for (size_t i = 0; i < length && !bits.failed; ++i) {
        unsigned channel = channel_at(i);
        uint8_t delta = (uint8_t)(input[i] - previous[channel]);
        previous[channel] = input[i];
        write_symbol(&bits, &trees[channel], delta);
    }
    return bits.failed ? 0 : (bits.position + 7) / 8;
}

size_t chd_av_encode(const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size < 12 || memcmp(input, "chav", 4) != 0) {
        return 0;
    }
    unsigned meta = input[4], channels = input[5], samples = be16(input + 6);
    unsigned width = be16(input + 8), height = be16(input + 10);
    size_t header = 10 + 2 * channels;
    size_t raw = 12 + meta + 2 * (size_t)channels * samples;
    size_t stride = 2 * (size_t)width;
    if (channels > AUDIO_CHANNELS || header + meta > capacity || raw > size
        || width % 2 != 0 || (height != 0 && stride > (size - raw) / height)) {
        return 0;
    }
    size_t raw_end = raw + stride * height;
    for (size_t i = raw_end; i < size; ++i) {
        if (input[i] != 0) {
            return 0;
        }
    }
    memcpy(output, input + 4, 8);
    put16(output + 8, channels != 0 ? 0xffff : 0);
    memcpy(output + header, input + 12, meta);
    size_t offset = header + meta;
    for (unsigned channel = 0; channel < channels; ++channel) {
        size_t length = 0;
        if (samples != 0) {
            length = chd_flac_encode(input + 12 + meta + 2 * (size_t)channel * samples, 2 * samples,
                                     output + offset, capacity - offset, 1, 48000, samples < 16 ? 16 : samples, 1);
            if (length == 0 || length > 0xffff) {
                return 0;
            }
        }
        put16(output + 10 + 2 * channel, (unsigned)length);
        offset += length;
    }
    if (raw_end > raw) {
        size_t length = encode_video(input + raw, raw_end - raw, output + offset, capacity - offset);
        if (length == 0) {
            return 0;
        }
        offset += length;
    }
    return offset;
}
