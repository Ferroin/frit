# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-3-Clause

'''Native compressors for deterministic ZIP archives written by frit.

   TorrentZip and RVZSTD archives are only reproducible when their
   members are compressed by specific releases of zlib and zstd with
   specific settings. This package provides streaming compressors built
   from vendored copies of those libraries, which are linked directly into
   the extension module; copies provided by the system are not used:

   - DeflateCompressor produces raw deflate streams with zlib 1.1.3, of
     which only the deflate code is built.
   - ZstdCompressor produces zstd frames with zstd, including in the
     multithreaded mode of zstd that RVZSTD requires.

   ZLIB_VERSION and ZSTD_VERSION are the versions of the linked libraries.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.native.zip._zip',
    'typing',
)

from typing import Final

from ._zip import ZLIB_VERSION, ZSTD_VERSION, CompressionError, DeflateCompressor, ZstdCompressor

__all__: Final = (
    'CompressionError',
    'DeflateCompressor',
    'ZLIB_VERSION',
    'ZSTD_VERSION',
    'ZstdCompressor',
)
