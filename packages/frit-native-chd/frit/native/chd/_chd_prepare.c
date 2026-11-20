/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: BSD-3-Clause
 */

#include "_chd_prepare.h"

#include <stddef.h>

#include <dr_libs/dr_flac.h>
#include <frit_native_once.h>

static frit_native_once prepared = FRIT_NATIVE_ONCE_INIT;

static size_t read_nothing(void *user_data, void *buffer, size_t size)
{
    (void)user_data;
    (void)buffer;
    (void)size;
    return 0;
}

static drflac_bool32 seek_nowhere(void *user_data, int offset, drflac_seek_origin origin)
{
    (void)user_data;
    (void)offset;
    (void)origin;
    return DRFLAC_FALSE;
}

/*
 * dr_flac, which libchdr uses to decode FLAC hunks, checks for and caches
 * the instruction set extensions the CPU supports whenever it opens a
 * stream, without synchronization. On x86 it only reads the cached result
 * once the first check is complete. The check is made before the stream is
 * read, so opening an empty one completes it.
 */
static void prepare(void)
{
    drflac *flac = drflac_open(read_nothing, seek_nowhere, NULL, NULL, NULL);

    if (flac != NULL) {
        drflac_close(flac);
    }
}

void frit_native_chd_prepare(void)
{
    frit_native_call_once(&prepared, prepare);
}
