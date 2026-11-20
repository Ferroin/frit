/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: BSD-2-Clause
 */

#ifndef FRIT_NATIVE_ARCHIVE_PREPARE_H
#define FRIT_NATIVE_ARCHIVE_PREPARE_H

/*
 * Prepare libarchive and the libraries it uses for use from any thread of
 * any interpreter in the process. It MUST be called before libarchive is
 * used, and MAY be called any number of times from any thread.
 */
void frit_native_archive_prepare(void);

#endif
