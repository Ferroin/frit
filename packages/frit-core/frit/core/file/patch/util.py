# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for implementing patch types.'''

import logging
import re

from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy import os
lazy import zlib

lazy from pathlib import Path

lazy from ...types.format import FormatMatch
lazy from ...util import file_size, read_exact, stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final

    from .. import FileObjectInfo
    from ...types.file import ROBinary

_LOGGER: Final = logging.getLogger(__name__)

CRC32_BLOCK_SIZE: Final = 1024 * 1024
DIFF_BLOCK_SIZE: Final = 0x10000

_NONZERO: Final = re.compile(rb'[^\x00]+')


def read_padded(file: ROBinary, size: int, offset: int, count: int) -> bytes:
    '''Read count bytes at offset, reading bytes past size as zero.'''
    if offset >= size:
        return bytes(count)

    file.seek(offset, os.SEEK_SET)
    return read_exact(file, min(count, size - offset)).ljust(count, b'\0')


def diff_runs(
    source: ROBinary, source_size: int, target: ROBinary, target_size: int, length: int,
    /, *, block_size: int = DIFF_BLOCK_SIZE,
) -> Iterator[range]:
    '''Yield the maximal ranges within the first length bytes where source and target differ.

       Bytes past the end of either file read as zero. The files are
       compared in blocks, and ranges continuing across block boundaries
       are merged. The stream positions of both files are not preserved.'''
    pending: int | None = None

    for offset in range(0, length, block_size):
        count = min(block_size, length - offset)
        a = read_padded(source, source_size, offset, count)
        b = read_padded(target, target_size, offset, count)

        if a == b:
            if pending is not None:
                yield range(pending, offset)
                pending = None

            continue

        xored = (int.from_bytes(a) ^ int.from_bytes(b)).to_bytes(count)

        for match in _NONZERO.finditer(xored):
            start, end = offset + match.start(), offset + match.end()

            if pending is not None:
                if start == offset:
                    start = pending
                else:
                    yield range(pending, offset)

                pending = None

            if end == offset + count:
                pending = start
            else:
                yield range(start, end)

    if pending is not None:
        yield range(pending, length)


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


def combine_match(structure: bool, ext_match: FormatMatch) -> FormatMatch:
    '''Combine the result of checking the structure of a patch with the result of matching its file extension.'''
    if not structure:
        return FormatMatch.BAD_STRUCTURE if ext_match > FormatMatch.NO_MATCH else FormatMatch.NO_MATCH

    return FormatMatch.FULL_MATCH if ext_match > FormatMatch.NO_MATCH else FormatMatch.STRUCTURE_MATCH


@contextmanager
def patch_stream(file: Path | FileObjectInfo) -> Iterator[ROBinary]:
    '''Provide a stream holding a patch, for reading it at arbitrary positions during format detection.

       A path is opened for the duration and closed again afterwards.
       The stream of a FileObjectInfo is shared with other format
       matchers and with the open_file() cache, so its stream_lock() is
       held for the duration and its position is restored afterwards.'''
    if isinstance(file, Path):
        with file.open('rb') as stream:
            yield stream

        return

    with stream_lock(file.file):
        position = file.file.tell()

        try:
            yield file.file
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
