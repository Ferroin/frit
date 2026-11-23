/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: BSD-2-Clause
 */

/* newlocale() and uselocale() are only declared for POSIX.1-2008. */
#if !defined(_WIN32) && !defined(_POSIX_C_SOURCE)
#  define _POSIX_C_SOURCE 200809L
#endif

#include "_archive_locale.h"

#if defined(_WIN32)

/*
 * On Windows, libarchive keeps the names of entries as wide characters, and
 * converts them to UTF-8 without regard to the locale.
 */
void frit_native_archive_locale_prepare(void)
{
}

void frit_native_archive_locale_enter(frit_native_archive_locale *saved)
{
    saved->previous = NULL;
    saved->changed = 0;
}

void frit_native_archive_locale_leave(const frit_native_archive_locale *saved)
{
    (void)saved;
}

#else

#  include <frit_native_once.h>
#  include <locale.h>
#  if defined(__APPLE__)
#    include <xlocale.h>
#  endif
#  include <stddef.h>

static frit_native_once prepared = FRIT_NATIVE_ONCE_INIT;

/* The UTF-8 locale, or (locale_t)0 if none is available. */
static locale_t utf8_locale = (locale_t)0;

/*
 * Create the locale used for libarchive. Only the character encoding is
 * changed, and the names of UTF-8 locales differ between platforms.
 */
static void prepare(void)
{
    static const char *const names[] = {"C.UTF-8", "C.utf8", "UTF-8", "en_US.UTF-8"};
    size_t i;

    for (i = 0; i < sizeof(names) / sizeof(names[0]) && utf8_locale == (locale_t)0; i++) {
        utf8_locale = newlocale(LC_CTYPE_MASK, names[i], (locale_t)0);
    }
}

void frit_native_archive_locale_prepare(void)
{
    frit_native_call_once(&prepared, prepare);
}

void frit_native_archive_locale_enter(frit_native_archive_locale *saved)
{
    locale_t previous = (locale_t)0;

    if (utf8_locale != (locale_t)0) {
        previous = uselocale(utf8_locale);
    }

    saved->previous = (void *)previous;
    saved->changed = previous != (locale_t)0;
}

void frit_native_archive_locale_leave(const frit_native_archive_locale *saved)
{
    if (saved->changed) {
        (void)uselocale((locale_t)saved->previous);
    }
}

#endif
