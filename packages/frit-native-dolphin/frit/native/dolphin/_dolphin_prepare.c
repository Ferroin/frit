/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "_dolphin_prepare.h"

#include <frit_native_once.h>
#include <wolfssl/wolfcrypt/aes.h>

static frit_native_once prepared = FRIT_NATIVE_ONCE_INIT;

/*
 * wolfCrypt checks for and caches the support of the CPU for AES
 * instructions during the first key setup in the process, without
 * synchronization, and only reads the cached result afterwards. Setting up
 * a key once completes the check.
 */
static void prepare(void)
{
    static const byte key[16] = {0};
    Aes aes;

    if (wc_AesInit(&aes, NULL, INVALID_DEVID) == 0) {
        /* The check is made whether or not the key setup succeeds. */
        (void)wc_AesSetKey(&aes, key, (word32)sizeof(key), NULL, AES_ENCRYPTION);
        wc_AesFree(&aes);
    }
}

void frit_native_dolphin_prepare(void)
{
    frit_native_call_once(&prepared, prepare);
}
