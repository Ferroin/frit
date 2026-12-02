/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: LGPL-2.1-or-later
 */

#ifndef FRIT_NATIVE_SEVEN_ZIP_BRIDGE_H
#define FRIT_NATIVE_SEVEN_ZIP_BRIDGE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    void *context;
    int (*read)(void *, uint32_t, void *, uint32_t, uint32_t *);
    int (*seek)(void *, uint32_t, int64_t, unsigned, uint64_t *);
    int (*write)(void *, uint32_t, const void *, uint32_t);
    int (*truncate)(void *, uint64_t);
    const char *volume_name;
    int (*open_volume)(void *, const char *, uint32_t *);
    int (*check_size)(void *, uint64_t);
} frit_native_seven_zip_io;

typedef struct {
    const char *name;
    uint64_t size;
    uint32_t crc;
    uint32_t attributes;
    uint64_t times[3];
    unsigned flags;
} frit_native_seven_zip_member;

enum {
    FRIT_NATIVE_SEVEN_ZIP_DIRECTORY = 1,
    FRIT_NATIVE_SEVEN_ZIP_CRC = 2,
    FRIT_NATIVE_SEVEN_ZIP_ATTRIBUTES = 4,
    FRIT_NATIVE_SEVEN_ZIP_CTIME = 8,
    FRIT_NATIVE_SEVEN_ZIP_ATIME = 16,
    FRIT_NATIVE_SEVEN_ZIP_MTIME = 32,
    FRIT_NATIVE_SEVEN_ZIP_ANTI = 64
};

typedef struct {
    const char *name;
    const char *value;
    uint32_t number;
    unsigned kind;
} frit_native_seven_zip_property;

enum {
    FRIT_NATIVE_SEVEN_ZIP_PROPERTY_EMPTY,
    FRIT_NATIVE_SEVEN_ZIP_PROPERTY_STRING,
    FRIT_NATIVE_SEVEN_ZIP_PROPERTY_NUMBER,
    FRIT_NATIVE_SEVEN_ZIP_PROPERTY_BOOL
};

typedef int (*frit_native_seven_zip_visit)(void *, const frit_native_seven_zip_member *);

enum { FRIT_NATIVE_SEVEN_ZIP_OK, FRIT_NATIVE_SEVEN_ZIP_ERROR, FRIT_NATIVE_SEVEN_ZIP_CRC_ERROR, FRIT_NATIVE_SEVEN_ZIP_MEMORY_ERROR };

/* Readable archive types. The values for the secondary handlers are the upstream 7-Zip format IDs. */
enum frit_native_seven_zip_format {
    FRIT_NATIVE_SEVEN_ZIP_FORMAT_7Z = 0,
    FRIT_NATIVE_SEVEN_ZIP_FORMAT_ARJ = 4,
    FRIT_NATIVE_SEVEN_ZIP_FORMAT_CAB = 8,
    FRIT_NATIVE_SEVEN_ZIP_FORMAT_XAR = 0xe1
};

/* List members in native item order, copying each transient descriptor through visit. */
int frit_native_seven_zip_list(const frit_native_seven_zip_io *, uint8_t, const char *, frit_native_seven_zip_visit);

/* Extract sorted item indices to the callback selected by each index. */
int frit_native_seven_zip_extract(const frit_native_seven_zip_io *, uint8_t, const char *, const uint32_t *, uint32_t);

/* Create a new archive using native 7-Zip handler properties. */
int frit_native_seven_zip_write(const frit_native_seven_zip_io *, const char *, const frit_native_seven_zip_member *, uint32_t,
    const frit_native_seven_zip_property *, uint32_t);

#ifdef __cplusplus
}
#endif

#endif
