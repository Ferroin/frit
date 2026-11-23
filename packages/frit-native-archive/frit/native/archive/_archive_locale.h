/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: BSD-2-Clause
 */

#ifndef FRIT_NATIVE_ARCHIVE_LOCALE_H
#define FRIT_NATIVE_ARCHIVE_LOCALE_H

/*
 * The locale of a thread from before frit_native_archive_locale_enter() was
 * called, which frit_native_archive_locale_leave() restores. Its contents
 * MUST NOT be used otherwise.
 */
typedef struct frit_native_archive_locale {
    void *previous;
    int changed;
} frit_native_archive_locale;

/*
 * Create the UTF-8 locale that frit_native_archive_locale_enter() uses. It
 * MUST be called before frit_native_archive_locale_enter(), and MAY be called
 * any number of times from any thread.
 */
void frit_native_archive_locale_prepare(void);

/*
 * Make the character encoding of the locale of the calling thread UTF-8, and
 * save its previous locale to saved. libarchive converts the names of
 * entries to the character encoding of the current locale, and drops names
 * that cannot be converted, so this keeps any name from being lost. Only the
 * calling thread is affected. Where libarchive does not depend on the locale,
 * or no UTF-8 locale is available, nothing is changed. Every call MUST be
 * matched by a call of frit_native_archive_locale_leave() on the same thread
 * with the same saved, and calls MAY be nested.
 */
void frit_native_archive_locale_enter(frit_native_archive_locale *saved);

/*
 * Restore the locale of the calling thread that
 * frit_native_archive_locale_enter() saved to saved.
 */
void frit_native_archive_locale_leave(const frit_native_archive_locale *saved);

#endif
