# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for implementing patch types.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.patch.exceptions',
    'frit.util',
    'logging',
    'os',
    'pathlib',
    'typing',
    'zlib',
)

import logging
import os
import zlib

from pathlib import Path
from typing import TYPE_CHECKING

from ...util import file_size

if TYPE_CHECKING:
    from typing import Final

    from .. import FileObjectInfo
    from ...types.file import ROBinary

_LOGGER: Final = logging.getLogger(__name__)

CRC32_BLOCK_SIZE: Final = 1024 * 1024


def range_overlap(r1: range, r2: range) -> range | None:
    '''Return a range representing the overlap between r1 and r2.

       Returns None if there is no overlap.

       This assumes a step of 1 for both ranges.'''
    start = max(r1.start, r2.start)
    end = min(r1.stop, r2.stop)

    if start >= end:
        return None

    return range(start, end)


def read_patch_data(file: Path | FileObjectInfo) -> bytes:
    '''Read a complete patch from a path or from the start of a FileObjectInfo stream.

       The stream position is restored afterwards, because the stream is
       shared with other format matchers and with the open_file() cache.'''
    if isinstance(file, Path):
        return file.read_bytes()

    position = file.file.tell()

    try:
        file.file.seek(0, os.SEEK_SET)
        return file.file.read(-1)
    finally:
        file.file.seek(position, os.SEEK_SET)


def file_crc32(file: ROBinary) -> int:
    '''Calculate the CRC32 of a file.

       This works in blocks of 1 MiB at a time to limit memory usage.'''
    _LOGGER.info('Computing CRC32 checksum of file')
    sz = file_size(file)
    blocks = sz // CRC32_BLOCK_SIZE + 1
    cur = file.tell()
    file.seek(0, os.SEEK_SET)
    block = file.read(CRC32_BLOCK_SIZE)
    crc = zlib.crc32(block)

    for idx in range(1, blocks):
        block = file.read(CRC32_BLOCK_SIZE)
        crc = zlib.crc32(block, crc)

    file.seek(cur, os.SEEK_SET)

    return crc
