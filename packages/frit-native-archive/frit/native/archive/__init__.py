# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-2-Clause

'''Native libarchive bindings for frit.

   The bindings are read-only and cover what frit needs from libarchive:
   listing the entries of an archive, reading the data of individual
   entries in any order, and checking whether a file is an archive in a
   given set of formats. Archives may be read from a path or from any
   seekable binary stream, so disc image filesystems such as ISO 9660 can
   be read from tracks that are not regular files.

   libarchive and the compression libraries it uses are built from
   vendored copies and linked directly into the extension module; copies
   provided by the system are not used.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.native.archive._archive',
    'typing',
)

from typing import Final

from ._archive import FILTERS, FORMATS, LIBARCHIVE_VERSION, LIBRARY_VERSIONS, ArchiveError, ArchiveReader, Entry, is_archive

__all__: Final = (
    'FILTERS',
    'FORMATS',
    'LIBARCHIVE_VERSION',
    'LIBRARY_VERSIONS',
    'ArchiveError',
    'ArchiveReader',
    'Entry',
    'is_archive',
)
