# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for implementing patch types.'''

from __future__ import annotations

import logging
import os
import struct
import zlib

from typing import Final, cast

from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)

BE16: Final = struct.Struct('>H')
BE32: Final = struct.Struct('>L')

CRC32_BLOCK_SIZE: Final = 1024 * 1024


def range_overlap(r1: range, r2: range) -> range | None:
    '''Return a range representing the overlap betwen r1 and r2.

       Returns None if there is no overlap.

       This assumes a step of 1 for both ranges.'''
    start = max(r1.start, r2.start)
    end = min(r1.stop, r2.stop)

    if start >= end:
        return None

    return range(start, end)


def file_crc32(file: ROBinaryFile) -> int:
    '''Calculate the CRC32 of a file.

       This works in blocks of 1 MiB at a time to limit memory usage.'''
    _logger.info(f'Computing CRC32 checksum of {file.name}')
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


def file_size(file: ROBinaryFile) -> int:
    '''Determine the size of a file.'''
    cur = file.tell()
    size = file.seek(0, os.SEEK_END)
    file.seek(cur)
    return size


def be16_to_int(b: bytes) -> int:
    '''Convert a big-endian 16-bit value to an integer.'''
    return cast(int, BE16.unpack(b)[0])


def be24_to_int(b: bytes) -> int:
    '''Convert a big-endian 24-bit value to an integer.'''
    return (
        ((b[0] << 16) & 0xff0000) |
        ((b[1] << 8) & 0x00ff00) |
        (b[2] & 0x0000ff)
    )


def be32_to_int(b: bytes) -> int:
    '''Convert a big-endian 32-bit value to an integer.'''
    return cast(int, BE32.unpack(b)[0])


def ups_decode_int(b: bytes) -> tuple[int, int]:
    '''Decode a variable length integer as used by UPS and BPS patches.

       UPS/BPS patches use a variable length integer format for storing
       file offsets which encodes 7 bits of the integer per byte, and uses
       the high bit of the byte to indicate the last byte of the integer
       (if bit 0x80 is set, the byte is the last byte of the integer).

       Example encodings:

       - 2 is encoded as 0x82
       - 4127 is encoded as 0x1f 0x90
       - 65536 is encoded as 0x00 0x00 0x84

       Returns a 2-tuple of the decoded integer and the number of bytes
       consumed to decode it.

       If the integer does not terminate within the full length of `b`,
       a ValueError will be raised.'''
    ret = 0
    shift = 1
    idx = 0

    while idx < len(b):
        v = b[idx]
        ret += (v & 0x7f) * shift

        if (v & 0x80) != 0:
            break

        shift = shift << 7
        ret += shift
        idx += 1

    if idx < len(b):
        return (ret, idx + 1)

    raise ValueError('Integer terminator not found.')
