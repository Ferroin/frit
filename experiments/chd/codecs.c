/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "codecs.h"

#include <FLAC/stream_decoder.h>
#include <FLAC/stream_encoder.h>
#include <libchdr/cdrom.h>
#include <limits.h>
#include <lzma.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>
#include <zstd.h>

enum { SECTOR = 2352, SUBCODE = 96, FRAME = SECTOR + SUBCODE };
static const uint8_t sync_bytes[12] = { 0, 255, 255, 255, 255, 255, 255, 255, 255, 255, 255, 0 };

static size_t zlib_codec(const uint8_t *input, size_t size, uint8_t *output, size_t capacity, int encode)
{
    z_stream stream = { 0 };
    if (size > UINT_MAX || capacity > UINT_MAX) {
        return 0;
    }
    int status = encode ? deflateInit2(&stream, 9, Z_DEFLATED, -15, 8, Z_DEFAULT_STRATEGY) : inflateInit2(&stream, -15);
    if (status != Z_OK) {
        return 0;
    }
    stream.next_in = (z_const Bytef *)input;
    stream.avail_in = (uInt)size;
    stream.next_out = output;
    stream.avail_out = (uInt)capacity;
    status = encode ? deflate(&stream, Z_FINISH) : inflate(&stream, Z_FINISH);
    size_t written = (size_t)stream.total_out;
    if (encode) {
        (void)deflateEnd(&stream);
    } else {
        (void)inflateEnd(&stream);
    }
    return status == Z_STREAM_END ? written : 0;
}

static size_t lzma_codec(const uint8_t *input, size_t size, uint8_t *output, size_t capacity, int encode)
{
    lzma_options_lzma options;
    if (lzma_lzma_preset(&options, 6)) {
        return 0;
    }
    const size_t hunk_size = encode ? size : capacity;
    uint32_t dictionary = 4096;
    while (dictionary < hunk_size && dictionary < (1u << 26)) {
        dictionary = (dictionary & (dictionary - 1)) == 0 ? dictionary + dictionary / 2 : dictionary / 3 * 4;
    }
    options.dict_size = dictionary;
    options.ext_flags = encode ? 0 : LZMA_LZMA1EXT_ALLOW_EOPM;
    lzma_set_ext_size(options, capacity);
    const lzma_filter filters[] = { { LZMA_FILTER_LZMA1EXT, &options }, { LZMA_VLI_UNKNOWN, NULL } };
    size_t written = 0;
    lzma_ret status;
    if (encode) {
        status = lzma_raw_buffer_encode(filters, NULL, input, size, output, &written, capacity);
    } else {
        size_t consumed = 0;
        status = lzma_raw_buffer_decode(filters, NULL, input, &consumed, size, output, &written, capacity);
    }
    return status == LZMA_OK ? written : 0;
}

struct flac_buffer {
    uint8_t header[42];
    const uint8_t *input;
    uint8_t *output;
    size_t size;
    size_t capacity;
    size_t position;
    size_t written;
    unsigned channels;
    int big_endian;
    int failed;
};

static FLAC__StreamDecoderReadStatus flac_read(const FLAC__StreamDecoder *decoder, FLAC__byte out[], size_t *length, void *data)
{
    (void)decoder;
    struct flac_buffer *buffer = data;
    size_t available;
    const uint8_t *source;
    if (buffer->position < sizeof(buffer->header)) {
        available = sizeof(buffer->header) - buffer->position;
        source = buffer->header + buffer->position;
    } else {
        size_t offset = buffer->position - sizeof(buffer->header);
        available = buffer->size - offset;
        source = buffer->input + offset;
    }
    if (available == 0) {
        *length = 0;
        return FLAC__STREAM_DECODER_READ_STATUS_END_OF_STREAM;
    }
    if (*length > available) {
        *length = available;
    }
    memcpy(out, source, *length);
    buffer->position += *length;
    return FLAC__STREAM_DECODER_READ_STATUS_CONTINUE;
}

static FLAC__StreamDecoderTellStatus flac_tell(const FLAC__StreamDecoder *decoder, FLAC__uint64 *offset, void *data)
{
    (void)decoder;
    *offset = ((struct flac_buffer *)data)->position;
    return FLAC__STREAM_DECODER_TELL_STATUS_OK;
}

static FLAC__StreamDecoderWriteStatus flac_samples(
    const FLAC__StreamDecoder *decoder, const FLAC__Frame *frame, const FLAC__int32 *const samples[], void *data)
{
    (void)decoder;
    struct flac_buffer *buffer = data;
    unsigned channels = frame->header.channels;
    size_t length = (size_t)frame->header.blocksize * channels * 2;
    if (channels != buffer->channels || frame->header.bits_per_sample != 16 || length > buffer->capacity - buffer->written) {
        return FLAC__STREAM_DECODER_WRITE_STATUS_ABORT;
    }
    uint8_t *output = buffer->output + buffer->written;
    for (unsigned sample = 0; sample < frame->header.blocksize; ++sample) {
        for (unsigned channel = 0; channel < channels; ++channel) {
            uint16_t value = (uint16_t)samples[channel][sample];
            output[buffer->big_endian] = (uint8_t)value;
            output[!buffer->big_endian] = (uint8_t)(value >> 8);
            output += 2;
        }
    }
    buffer->written += length;
    return FLAC__STREAM_DECODER_WRITE_STATUS_CONTINUE;
}

static void flac_error(const FLAC__StreamDecoder *decoder, FLAC__StreamDecoderErrorStatus status, void *data)
{
    (void)decoder;
    (void)status;
    ((struct flac_buffer *)data)->failed = 1;
}

size_t chd_flac_decode(const uint8_t *input, size_t size, uint8_t *output, size_t output_size,
                       unsigned channels, unsigned rate, unsigned block, int big_endian)
{
    struct flac_buffer buffer = {
        .header = { 'f', 'L', 'a', 'C', 0x80, 0, 0, 34 },
        .input = input, .output = output, .size = size, .capacity = output_size,
        .channels = channels, .big_endian = big_endian,
    };
    buffer.header[8] = buffer.header[10] = (uint8_t)(block >> 8);
    buffer.header[9] = buffer.header[11] = (uint8_t)block;
    uint32_t properties = (rate << 12) | ((channels - 1) << 9) | (15 << 4);
    for (unsigned i = 0; i < 3; ++i) {
        buffer.header[18 + i] = (uint8_t)(properties >> (16 - 8 * i));
    }
    FLAC__StreamDecoder *decoder = FLAC__stream_decoder_new();
    if (decoder == NULL) {
        return 0;
    }
    size_t consumed = 0;
    if (FLAC__stream_decoder_init_stream(decoder, flac_read, NULL, flac_tell, NULL, NULL, flac_samples, NULL, flac_error, &buffer)
        == FLAC__STREAM_DECODER_INIT_STATUS_OK) {
        while (!buffer.failed && buffer.written < output_size) {
            if (!FLAC__stream_decoder_process_single(decoder)
                || FLAC__stream_decoder_get_state(decoder) == FLAC__STREAM_DECODER_END_OF_STREAM) {
                break;
            }
        }
        FLAC__uint64 offset = 0;
        if (!buffer.failed && buffer.written == output_size && FLAC__stream_decoder_get_decode_position(decoder, &offset)
            && offset > sizeof(buffer.header) && offset - sizeof(buffer.header) <= size) {
            consumed = (size_t)(offset - sizeof(buffer.header));
        }
    }
    FLAC__stream_decoder_delete(decoder);
    return consumed;
}

static FLAC__StreamEncoderWriteStatus flac_frames(const FLAC__StreamEncoder *encoder, const FLAC__byte input[],
                                                  size_t size, unsigned samples, unsigned frame, void *data)
{
    (void)encoder;
    (void)frame;
    struct flac_buffer *buffer = data;
    if (samples == 0) {
        return FLAC__STREAM_ENCODER_WRITE_STATUS_OK; /* STREAMINFO and other metadata */
    }
    if (size > buffer->capacity - buffer->written) {
        return FLAC__STREAM_ENCODER_WRITE_STATUS_FATAL_ERROR;
    }
    memcpy(buffer->output + buffer->written, input, size);
    buffer->written += size;
    return FLAC__STREAM_ENCODER_WRITE_STATUS_OK;
}

size_t chd_flac_encode(const uint8_t *input, size_t size, uint8_t *output, size_t capacity,
                       unsigned channels, unsigned rate, unsigned block, int big_endian)
{
    if (size % (2 * channels) || size / (2 * channels) > UINT_MAX || size / 2 > SIZE_MAX / sizeof(FLAC__int32)) {
        return 0;
    }
    FLAC__int32 *samples = malloc(size / 2 * sizeof(*samples));
    FLAC__StreamEncoder *encoder = FLAC__stream_encoder_new();
    size_t written = 0;
    if (samples != NULL && encoder != NULL) {
        for (size_t i = 0; i < size / 2; ++i) {
            const uint8_t *sample = input + 2 * i;
            samples[i] = (int16_t)(((unsigned)sample[!big_endian] << 8) | sample[big_endian]);
        }
        struct flac_buffer buffer = { .output = output, .capacity = capacity };
        if (FLAC__stream_encoder_set_channels(encoder, channels)
            && FLAC__stream_encoder_set_bits_per_sample(encoder, 16)
            && FLAC__stream_encoder_set_sample_rate(encoder, rate)
            && FLAC__stream_encoder_set_compression_level(encoder, 8)
            && FLAC__stream_encoder_set_blocksize(encoder, block)
            && FLAC__stream_encoder_init_stream(encoder, flac_frames, NULL, NULL, NULL, &buffer) == FLAC__STREAM_ENCODER_INIT_STATUS_OK
            && FLAC__stream_encoder_process_interleaved(encoder, samples, (unsigned)(size / (2 * channels)))
            && FLAC__stream_encoder_finish(encoder)) {
            written = buffer.written;
        }
    }
    if (encoder != NULL) {
        FLAC__stream_encoder_delete(encoder);
    }
    free(samples);
    return written;
}

static unsigned flac_block(size_t samples, unsigned maximum)
{
    while (samples > maximum) {
        samples /= 2;
    }
    return (unsigned)samples;
}

static void cd_codecs(enum chd_codec codec, enum chd_codec *base, enum chd_codec *sub)
{
    *base = codec == CHD_CDZL ? CHD_ZLIB : codec == CHD_CDZS ? CHD_ZSTD : CHD_LZMA;
    *sub = codec == CHD_CDZS ? CHD_ZSTD : CHD_ZLIB;
}

static int cd_decode(enum chd_codec codec, const uint8_t *input, size_t size, uint8_t *output, size_t length)
{
    if (length % FRAME != 0) {
        return -1;
    }
    size_t frames = length / FRAME;
    size_t base_length = frames * SECTOR;
    size_t sub_length = frames * SUBCODE;
    uint8_t *split = malloc(length);
    if (split == NULL) {
        return -1;
    }
    const uint8_t *bitmap = NULL;
    size_t offset = 0;
    int result = -1;
    if (codec == CHD_CDFL) {
        offset = chd_flac_decode(input, size, split, base_length, 2, 44100, flac_block(base_length / 4, SECTOR), 1);
        if (offset == 0) {
            goto done;
        }
    } else {
        size_t bitmap_length = (frames + 7) / 8;
        size_t header = bitmap_length + (length < 65536 ? 2 : 3);
        if (header > size) {
            goto done;
        }
        size_t base_size = 0;
        for (size_t i = bitmap_length; i < header; ++i) {
            base_size = (base_size << 8) | input[i];
        }
        enum chd_codec base, sub;
        cd_codecs(codec, &base, &sub);
        if (base_size > size - header || chd_decode(base, input + header, base_size, split, base_length)) {
            goto done;
        }
        bitmap = input;
        offset = header + base_size;
    }
    if (chd_decode(codec == CHD_CDZS ? CHD_ZSTD : CHD_ZLIB, input + offset, size - offset, split + base_length, sub_length)) {
        goto done;
    }
    for (size_t i = 0; i < frames; ++i) {
        uint8_t *sector = output + i * FRAME;
        memcpy(sector, split + i * SECTOR, SECTOR);
        memcpy(sector + SECTOR, split + base_length + i * SUBCODE, SUBCODE);
        if (bitmap != NULL && (bitmap[i / 8] & (1u << (i % 8)))) {
            memcpy(sector, sync_bytes, sizeof(sync_bytes));
            ecc_generate(sector);
        }
    }
    result = 0;
done:
    free(split);
    return result;
}

static size_t cd_encode(enum chd_codec codec, const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size % FRAME != 0) {
        return 0;
    }
    size_t frames = size / FRAME;
    size_t base_length = frames * SECTOR;
    size_t sub_length = frames * SUBCODE;
    size_t bitmap_length = (frames + 7) / 8;
    size_t header = codec == CHD_CDFL ? 0 : bitmap_length + (size < 65536 ? 2 : 3);
    if (capacity <= header) {
        return 0;
    }
    uint8_t *split = malloc(size);
    if (split == NULL) {
        return 0;
    }
    memset(output, 0, header);
    for (size_t i = 0; i < frames; ++i) {
        uint8_t *sector = split + i * SECTOR;
        memcpy(sector, input + i * FRAME, SECTOR);
        memcpy(split + base_length + i * SUBCODE, input + i * FRAME + SECTOR, SUBCODE);
        if (header && memcmp(sector, sync_bytes, sizeof(sync_bytes)) == 0 && ecc_verify(sector)) {
            output[i / 8] |= (uint8_t)(1u << (i % 8));
            memset(sector, 0, sizeof(sync_bytes));
            ecc_clear(sector);
        }
    }
    enum chd_codec base, sub;
    cd_codecs(codec, &base, &sub);
    size_t base_size = codec == CHD_CDFL
        ? chd_flac_encode(split, base_length, output, capacity, 2, 44100, flac_block(base_length / 4, SECTOR), 1)
        : chd_encode(base, split, base_length, output + header, capacity - header);
    size_t offset = header + base_size;
    size_t sub_size = 0;
    if (base_size != 0 && offset < capacity && (header == 0 || base_size < (1u << (8 * (header - bitmap_length))))) {
        for (size_t i = header, length = base_size; i > bitmap_length; length >>= 8) {
            output[--i] = (uint8_t)length;
        }
        sub_size = chd_encode(sub, split + base_length, sub_length, output + offset, capacity - offset);
    }
    free(split);
    return sub_size != 0 ? offset + sub_size : 0;
}

int chd_decode(enum chd_codec codec, const uint8_t *input, size_t size, uint8_t *output, size_t output_size)
{
    if (size == 0 || output_size == 0) {
        return -1;
    }
    switch (codec) {
        case CHD_ZLIB:
            return zlib_codec(input, size, output, output_size, 0) == output_size ? 0 : -1;
        case CHD_ZSTD:
            return ZSTD_decompress(output, output_size, input, size) == output_size ? 0 : -1;
        case CHD_LZMA:
            return lzma_codec(input, size, output, output_size, 0) == output_size ? 0 : -1;
        case CHD_HUFF:
            return chd_huff_decode(input, size, output, output_size);
        case CHD_FLAC:
            if (output_size % 4 != 0 || (input[0] != 'L' && input[0] != 'B')) {
                return -1;
            }
            return chd_flac_decode(input + 1, size - 1, output, output_size, 2, 44100,
                                  flac_block(output_size / 4, 2048), input[0] == 'B') != 0 ? 0 : -1;
        case CHD_CDZL: case CHD_CDZS: case CHD_CDLZ: case CHD_CDFL:
            return cd_decode(codec, input, size, output, output_size);
        case CHD_AVHU:
            return chd_av_decode(input, size, output, output_size);
    }
    return -1;
}

size_t chd_encode(enum chd_codec codec, const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size == 0 || capacity == 0) {
        return 0;
    }
    switch (codec) {
        case CHD_ZLIB:
            return zlib_codec(input, size, output, capacity, 1);
        case CHD_ZSTD: {
            size_t length = ZSTD_compress(output, capacity, input, size, 3);
            return ZSTD_isError(length) ? 0 : length;
        }
        case CHD_LZMA:
            return lzma_codec(input, size, output, capacity, 1);
        case CHD_HUFF:
            return chd_huff_encode(input, size, output, capacity);
        case CHD_FLAC: {
            if (size % 4 != 0 || capacity < 2) {
                return 0;
            }
            unsigned block = flac_block(size / 4, 2048);
            output[0] = 'L';
            size_t length = chd_flac_encode(input, size, output + 1, capacity - 1, 2, 44100, block, 0);
            return length != 0 ? length + 1 : 0;
        }
        case CHD_CDZL: case CHD_CDZS: case CHD_CDLZ: case CHD_CDFL:
            return cd_encode(codec, input, size, output, capacity);
        case CHD_AVHU:
            return chd_av_encode(input, size, output, capacity);
    }
    return 0;
}
