# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-3-Clause

'''Native libchdr bindings for frit.

   The bindings are read-only and cover what frit needs from libchdr:
   decompressing individual hunks of a CHD file, optionally with the help
   of a parent CHD. Files may be read from a path or from any seekable
   binary stream. Headers, hunk maps, and metadata are not exposed, as
   frit parses those itself.

   libchdr and the compression libraries it uses are built from vendored
   copies and linked directly into the extension module; copies provided
   by the system are not used.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.native.chd._chd',
    'typing',
)

from typing import Final

from ._chd import CODECS, LIBCHDR_VERSION, ChdError, ChdReader

__all__: Final = (
    'CODECS',
    'LIBCHDR_VERSION',
    'ChdError',
    'ChdReader',
)
