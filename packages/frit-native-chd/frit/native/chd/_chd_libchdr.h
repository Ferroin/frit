/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: BSD-3-Clause
 */

#ifndef FRIT_NATIVE_CHD_LIBCHDR_H
#define FRIT_NATIVE_CHD_LIBCHDR_H

#include "libchdr/chd.h"

/* Open a handle that borrows the hunk map from map_owner, if supplied. */
chd_error frit_native_chd_open_shared(
    const core_file_callbacks *callbacks, const void *user_data, int mode, chd_file *parent, const chd_file *map_owner, chd_file **chd);

/* Return the byte length and offset of a hunk stored directly in this CHD, or zero for a reference. */
uint32_t frit_native_chd_hunk_span(const chd_file *chd, uint32_t index, uint64_t *offset);

#endif
