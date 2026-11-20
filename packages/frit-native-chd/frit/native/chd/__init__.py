# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-3-Clause

'''Native libchdr bindings for frit.

   The bindings are read-only and cover what frit needs from libchdr:
   decompressing hunks of a CHD file, optionally with the help of a parent
   CHD and on several threads at once. Files may be read from a path or
   from any seekable binary stream. Headers, hunk maps, and metadata are
   not exposed, as frit parses those itself, but the module provides
   native implementations of the costliest parts of that: decoding the
   compressed hunk maps of version 5 CHDs, computing the CRC-16 of hunks,
   and extracting the sector data from CD frames.

   libchdr and the compression libraries it uses are built from vendored
   copies and linked directly into the extension module; copies provided
   by the system are not used.'''

lazy from typing import Final

lazy from ._chd import CODECS, LIBCHDR_VERSION, ChdError, ChdReader, crc16, decode_map_v5, encode_huff, extract_frames, strip_cd_ecc

__all__: Final = (
    'CODECS',
    'LIBCHDR_VERSION',
    'ChdError',
    'ChdReader',
    'crc16',
    'decode_map_v5',
    'encode_huff',
    'extract_frames',
    'strip_cd_ecc',
)
