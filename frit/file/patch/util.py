# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for implementing patch types.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.patch.exceptions',
    'frit.util',
    'logging',
    'os',
    'typing',
    'zlib',
)

import logging
import os
import zlib

from typing import TYPE_CHECKING

from .exceptions import ApplyFailed
from ...util import file_size

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary, WRBinary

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


def read_exact(file: ROBinary, size: int) -> bytes:
    '''Read a bounded region completely, rejecting premature EOF.'''
    result = bytearray()
    while len(result) < size:
        block = file.read(size - len(result))
        if not block:
            raise ApplyFailed('Unexpected end of source stream')
        result.extend(block)
    return bytes(result)


def write_all(file: WRBinary, data: bytes) -> None:
    '''Write every byte, rejecting stalled or invalid writes.'''
    offset = 0
    while offset < len(data):
        block = data[offset:offset + 65536]
        count = file.write(block)
        if count <= 0 or count > len(block):
            raise ApplyFailed('Target stream did not accept the requested data')
        offset += count
