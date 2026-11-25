/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "_dolphin_prepare.h"

#include <frit_native_crypto.h>
#include <frit_native_once.h>

static frit_native_once prepared = FRIT_NATIVE_ONCE_INIT;

void frit_native_dolphin_prepare(void)
{
    frit_native_call_once(&prepared, frit_native_crypto_init);
}
