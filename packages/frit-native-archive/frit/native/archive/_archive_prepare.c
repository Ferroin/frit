/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include "_archive_prepare.h"

#include <frit_native_once.h>
#include <lzma.h>

static frit_native_once prepared = FRIT_NATIVE_ONCE_INIT;

/*
 * liblzma selects the implementations of its CRC functions for the CPU in a
 * constructor where the compiler supports one. Elsewhere, such as with MSVC,
 * it does so on the first call of each of them, without synchronization,
 * and only reads the selection afterwards. Calling each of them once
 * completes the selection.
 */
static void prepare(void)
{
    static const uint8_t data[1] = {0};

    /* Only the selection is needed, not the checksums. */
    (void)lzma_crc32(data, sizeof(data), 0);
    (void)lzma_crc64(data, sizeof(data), 0);
}

void frit_native_archive_prepare(void)
{
    frit_native_call_once(&prepared, prepare);
}
