/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef FRIT_CHD_PROTOTYPE_HUNK_H
#define FRIT_CHD_PROTOTYPE_HUNK_H

#include <errno.h>
#include <sys/types.h>
#include <unistd.h>
#include <zlib.h>

static inline int chd_pread(int fd, uint8_t *data, size_t size, off_t offset)
{
    while (size != 0) {
        ssize_t count = pread(fd, data, size, offset);
        if (count < 0 && errno == EINTR) {
            continue;
        }
        if (count <= 0) {
            return -1;
        }
        data += count;
        size -= (size_t)count;
        offset += count;
    }
    return 0;
}

static inline uint16_t chd_crc16(const uint8_t *data, size_t size)
{
    static const uint16_t table[] = {
        0x0000, 0x1021, 0x2042, 0x3063, 0x4084, 0x50a5, 0x60c6, 0x70e7,
        0x8108, 0x9129, 0xa14a, 0xb16b, 0xc18c, 0xd1ad, 0xe1ce, 0xf1ef,
    };
    uint16_t crc = 0xffff;
    for (size_t i = 0; i < size; ++i) {
        crc ^= (uint16_t)((unsigned)data[i] << 8);
        crc = (uint16_t)(((unsigned)crc << 4) ^ table[crc >> 12]);
        crc = (uint16_t)(((unsigned)crc << 4) ^ table[crc >> 12]);
    }
    return crc;
}

static inline uint32_t chd_crc32(const uint8_t *data, size_t size)
{
    return (uint32_t)crc32_z(0, data, size);
}

#endif
