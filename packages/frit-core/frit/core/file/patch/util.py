# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for implementing patch types.'''

import logging
import re

from contextlib import contextmanager
from typing import TYPE_CHECKING, Protocol
lazy import os
lazy import zlib

lazy from bisect import bisect_left
lazy from pathlib import Path

lazy from ...types.format import FormatMatch
lazy from ...util import file_size, open_shared, read_exact, read_shared_bytes, stream_lock, write_all

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from typing import Final, Self

    from .. import FileObjectInfo
    from ...types.file import ROBinary, WRBinary

_LOGGER: Final = logging.getLogger(__name__)

CRC32_BLOCK_SIZE: Final = 1024 * 1024
DIFF_BLOCK_SIZE: Final = 0x10000
APPLY_BLOCK_SIZE: Final = 0x100000

_NONZERO: Final = re.compile(rb'[^\x00]+')


class OverlayRecord(Protocol):
    '''A patch record that replaces the bytes in its range with its data.'''

    @property
    def range(self: Self) -> range: ...

    @property
    def data(self: Self) -> bytes: ...


class RecordOverlay:
    '''Patched data built by writing records over a source file.

       Records are written in patch order, so later records overwrite
       earlier ones where they overlap. Bytes past the end of the source
       read as zero until a record writes them.

       Instances hold no mutable state, and are safe to share between
       threads as long as each source stream is only used by one
       thread at a time.'''
    __slots__ = ('_records', '_order', '_starts', '_max_record', '_name')

    def __init__(
        self: Self,
        records: Sequence[OverlayRecord],
        max_record: int,
        name: str,
    ) -> None:
        self._records = tuple(records)
        # Record indices sorted by offset, so blocks only consider records near them.
        self._order = tuple(sorted(range(len(self._records)), key=lambda index: self._records[index].range.start))
        self._starts = tuple(self._records[index].range.start for index in self._order)
        self._max_record = max_record
        self._name = name

    @property
    def extent(self: Self) -> int:
        '''The end of the furthest range written by any record.'''
        return max((record.range.stop for record in self._records if len(record.range) > 0), default=0)

    def block(self: Self, source: ROBinary, start: int, size: int) -> bytes:
        '''Return size bytes of patched data starting at start.

           The stream position of source is not preserved.'''
        region = range(start, start + size)

        source.seek(start, os.SEEK_SET)
        ret = bytearray(source.read(size).ljust(size, b'\0'))

        # No record covers more than max_record bytes, so only records starting
        # that far before the region can overlap it. They are applied in patch
        # order, since later records overwrite earlier ones.
        first = bisect_left(self._starts, region.start - self._max_record)
        last = bisect_left(self._starts, region.stop)

        for idx in sorted(self._order[first:last]):
            record = self._records[idx]
            overlap = range_overlap(region, record.range)

            if overlap is None:
                continue

            _LOGGER.debug(f'Applying patch {idx} from {self._name}')

            a1 = overlap.start - start
            a2 = overlap.start - record.range.start

            ret[a1:a1 + len(overlap)] = record.data[a2:a2 + len(overlap)]

        return bytes(ret)

    def write(self: Self, source: ROBinary, target: WRBinary, size: int) -> None:
        '''Write size bytes of patched data to target in a single pass.

           The data is written from the current position of target. The
           stream position of source is restored afterwards.'''
        position = source.tell()

        try:
            for offset in range(0, size, APPLY_BLOCK_SIZE):
                write_all(target, self.block(source, offset, min(APPLY_BLOCK_SIZE, size - offset)))
        finally:
            source.seek(position, os.SEEK_SET)


def read_padded(file: ROBinary, size: int, offset: int, count: int) -> bytes:
    '''Read count bytes at offset, reading bytes past size as zero.'''
    if offset >= size:
        return bytes(count)

    file.seek(offset, os.SEEK_SET)
    return read_exact(file, min(count, size - offset)).ljust(count, b'\0')


def diff_runs(
    source: ROBinary, source_size: int, target: ROBinary, target_size: int, length: int,
    /, *, block_size: int = DIFF_BLOCK_SIZE, progress: Callable[[int], None] | None = None,
) -> Iterator[range]:
    '''Yield the maximal ranges within the first length bytes where source and target differ.

       Bytes past the end of either file read as zero. The files are
       compared in blocks, and ranges continuing across block boundaries
       are merged. The stream positions of both files are not preserved.

       If `progress` is given, it is called after each block that leaves
       no range pending with the offset of the end of that block, once
       every range before that offset has been yielded and the consumer
       has resumed the iterator.'''
    pending: int | None = None

    for offset in range(0, length, block_size):
        count = min(block_size, length - offset)
        a = read_padded(source, source_size, offset, count)
        b = read_padded(target, target_size, offset, count)

        if a == b:
            if pending is not None:
                yield range(pending, offset)
                pending = None

            if progress is not None:
                progress(offset + count)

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

        if progress is not None and pending is None:
            progress(offset + count)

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
        return read_shared_bytes(file)

    position = file.file.tell()

    try:
        file.file.seek(0, os.SEEK_SET)
        return file.file.read(-1)
    finally:
        file.file.seek(position, os.SEEK_SET)


def match_patch_crc(file: Path | FileObjectInfo, magic: bytes, minimum: int) -> bool:
    '''Check a trailing little-endian CRC32 using bounded reads.'''
    with patch_stream(file) as stream:
        stream.seek(0, os.SEEK_SET)
        if stream.read(len(magic)) != magic:
            return False
        size = stream.seek(0, os.SEEK_END)
        if size < minimum:
            return False
        stream.seek(0, os.SEEK_SET)
        crc = 0
        remaining = size - 4
        while remaining:
            data = stream.read(min(remaining, CRC32_BLOCK_SIZE))
            if not data:
                return False
            crc = zlib.crc32(data, crc)
            remaining -= len(data)
        trailer = stream.read(4)
        return len(trailer) == 4 and int.from_bytes(trailer, 'little') == crc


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
        with open_shared(file) as stream:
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

    for _ in range(1, blocks):
        block = file.read(CRC32_BLOCK_SIZE)
        crc = zlib.crc32(block, crc)

    file.seek(cur, os.SEEK_SET)

    return crc


def read_at_most(file: ROBinary, offset: int, size: int) -> bytes:
    '''Read up to `size` bytes at `offset` using absolute positioning, which may return fewer at the end of the file.'''
    from .base import _storage_lock

    lock = _storage_lock(file)

    if lock is not None:
        with lock:
            file.seek(offset)
            return file.read(size)

    file.seek(offset)
    return file.read(size)


class PatchReadBuffer:
    '''Read nearby offsets from a bounded buffer owned by one patch generator.'''
    __slots__ = ('_data', '_file', '_offset', '_size')

    def __init__(self: Self, file: ROBinary, size: int) -> None:
        self._file = file
        self._size = size
        self._data = b''
        self._offset = 0

    def read(self: Self, offset: int, size: int, *, read_ahead: bool = True) -> bytes:
        start = offset - self._offset
        if start < 0 or start + size > len(self._data):
            if not read_ahead:
                return read_at_most(self._file, offset, size)
            self._data = read_at_most(self._file, offset, min(max(size, 65536), self._size - offset))
            self._offset = offset
            if len(self._data) < size:
                return read_at_most(self._file, offset, size)
            start = 0
        return self._data[start:start + size]


def match_length(
    source: Callable[[int, int], bytes], target: Callable[[int, int], bytes], start: int, offset: int, limit: int,
) -> int:
    '''Extend a verified seed in bounded blocks, including overlapping copies.'''
    length = 8
    while length < limit:
        size = min(4096, limit - length)
        left = source(start + length, size)
        right = target(offset + length, size)
        if left != right:
            index = 0
            while left[index] == right[index]:
                index += 1
            return length + index
        length += size
    return length
