/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: BSD-3-Clause
 */

#ifndef FRIT_NATIVE_CHD_PREPARE_H
#define FRIT_NATIVE_CHD_PREPARE_H

/*
 * Prepare libchdr for use from any thread of any interpreter in the process.
 * It MUST be called before libchdr is used, and MAY be called any number of
 * times from any thread.
 */
void frit_native_chd_prepare(void);

#endif
