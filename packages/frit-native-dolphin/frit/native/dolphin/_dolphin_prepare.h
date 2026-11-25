/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef FRIT_NATIVE_DOLPHIN_PREPARE_H
#define FRIT_NATIVE_DOLPHIN_PREPARE_H

/*
 * Prepare the cryptographic primitives of frit_native_crypto.h for use from
 * any thread of any interpreter in the process. It MUST be called before they
 * are used, and MAY be called any number of times from any thread.
 */
void frit_native_dolphin_prepare(void);

#endif
