# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read Colin Percival’s BSDIFF40 format using bounded disk-backed streams.

Wire layout and out-of-range source semantics: https://www.daemonology.net/bsdiff/
BSDIFF40 has no source size or checksum; verify() cannot confirm contents.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'bz2', 'frit.core.file.patch.exceptions', 'frit.core.file.patch.base',
    'frit.core.types.format', 'frit.core.util', 'pathlib', 'typing',
)

import bz2

from pathlib import Path
from typing import TYPE_CHECKING

from .base import Patch, Reader, check_limit, read_at
from .exceptions import InvalidPatch
from ...types.format import FormatMatch
from ...util import file_size, read_exact, write_all

if TYPE_CHECKING:
    from typing import Final, Self

    from .. import FileObjectInfo
    from ...types.file import ROBinary, RWBinaryFile


def _signed(data: bytes) -> int:
    value = int.from_bytes(data, 'little')
    return -(value & ((1 << 63) - 1)) if value >> 63 else value


def _decompress(reader: Reader, target: RWBinaryFile, maximum: int | None, decoded: int) -> int:
    decoder = bz2.BZ2Decompressor()
    size = 0
    try:
        while not decoder.eof:
            if decoder.needs_input:
                if reader.offset == reader.end:
                    raise InvalidPatch('Incomplete BSDIFF40 bzip2 stream')
                compressed = reader.read(min(65536, reader.end - reader.offset))
            else:
                compressed = b''
            block = decoder.decompress(compressed, max_length=65536)
            size += len(block)
            check_limit(decoded + size, maximum, 'Decoded BSDIFF40 data')
            target.seek(0, 2)
            write_all(target, block)
        if reader.offset != reader.end or decoder.unused_data:
            raise InvalidPatch('Trailing BSDIFF40 stream data')
    except (OSError, EOFError, ValueError) as error:
        raise InvalidPatch('Invalid BSDIFF40 bzip2 stream') from error
    return size


def _add_bytes(a: bytes | bytearray, b: bytes | bytearray) -> bytes:
    '''Add two equal-length byte strings bytewise, modulo 256.

       The low seven bits of every byte are added at once as one large
       integer, which cannot carry between bytes, and the top bit of each
       byte is then the exclusive or of both top bits and that carry.'''
    count = len(a)
    x, y = int.from_bytes(a), int.from_bytes(b)
    low = int.from_bytes(b'\x7f' * count)
    high = int.from_bytes(b'\x80' * count)
    return (((x & low) + (y & low)) ^ ((x ^ y) & high)).to_bytes(count)


class BSDiffPatch(
    Patch, name='BSDiff Patch', id='bsdiff', file_extensions=frozenset({'.bsdiff', '.bdf'}),
):
    '''Read all BSDIFF40 operations with configurable PatchLimits.'''
    __slots__ = ('_records', '_diff', '_extra')

    def _parse(self: Self) -> None:
        reader = Reader(self.storage, 0, self._patch_size)
        reader.read(8)
        control_size, diff_size, size = tuple(_signed(reader.read(8)) for _ in range(3))
        if min(control_size, diff_size, size) < 0:
            raise InvalidPatch('Negative BSDIFF40 section size')
        check_limit(size, self._limits.max_output_size, 'BSDIFF40 output')
        sections = []
        for length in (control_size, diff_size, reader.end - 0x20 - control_size - diff_size):
            start = reader.skip(length)
            sections.append(Reader(self.storage, start, length))
        # Append decoded streams to the snapshot; section readers stay bounded
        # to the original compressed regions even as the backing file grows.
        self.storage.seek(0, 2)
        decoded_start = self.storage.tell()
        decoded = 0
        sizes = []
        for section in sections:
            length = _decompress(section, self.storage, self._limits.max_decoded_size, decoded)
            sizes.append(length)
            decoded += length
        control, diff, extra = sizes
        if control % 24:
            raise InvalidPatch('Incomplete BSDIFF40 control triple')
        check_limit(control // 24, self._limits.max_records, 'BSDIFF40 control count')
        controls = Reader(self.storage, decoded_start, control)
        records = []
        output_size = diff_used = extra_used = 0
        while controls.offset < controls.end:
            add, copy, seek = tuple(_signed(controls.read(8)) for _ in range(3))
            if min(add, copy) < 0 or output_size + add + copy > size:
                raise InvalidPatch('BSDIFF40 control exceeds output size')
            diff_used += add
            extra_used += copy
            output_size += add + copy
            if diff_used > diff or extra_used > extra:
                raise InvalidPatch('BSDIFF40 control exceeds data stream')
            records.append((add, copy, seek))
        if output_size != size or diff_used != diff or extra_used != extra:
            raise InvalidPatch('BSDIFF40 stream sizes do not match controls')
        payloads = Reader(self.storage, decoded_start + control, diff + extra)
        self._diff = payloads.payload(diff)
        self._extra = payloads.payload(extra)
        self._size = size
        self._records = tuple(records)

    @classmethod
    def _match_format(
        cls: type[BSDiffPatch],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        if isinstance(file, Path):
            with file.open('rb') as stream:
                magic = stream.read(8)
        else:
            position = file.file.tell()
            try:
                magic = read_at(file.file, 0, min(8, file_size(file.file)))
            finally:
                file.file.seek(position)
        if magic != b'BSDIFF40':
            return FormatMatch.NO_MATCH
        ext_match = super()._match_format(file, ignore_extensions=ignore_extensions)
        return FormatMatch.FULL_MATCH if ext_match > FormatMatch.NO_MATCH else FormatMatch.STRUCTURE_MATCH

    def __eq__(self: Self, other: object) -> bool:
        return isinstance(other, BSDiffPatch) and (self._size, self._records, self._diff, self._extra) == (
            other._size, other._records, other._diff, other._extra,
        )

    def __hash__(self: Self) -> int:
        return hash((self._size, self._records, self._diff, self._extra))

    def verify(self: Self, file: ROBinary | None = None) -> bool:
        self._check_closed()
        return (self._source if file is None else file) is not None

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        position = source.tell()
        size = file_size(source)
        old = diff_offset = extra_offset = 0
        try:
            target.seek(0)
            target.truncate()
            for add, copy, seek in self._records:
                for start in range(0, add, 65536):
                    block = bytearray(read_at(self.storage, self._diff.offset + diff_offset + start, min(65536, add - start)))
                    offset = old + start
                    left, right = max(0, offset), min(size, offset + len(block))
                    if left < right:
                        source.seek(left)
                        start = left - offset
                        block[start:start + right - left] = _add_bytes(block[start:start + right - left], read_exact(source, right - left))
                    write_all(target, bytes(block))
                for start in range(0, copy, 65536):
                    write_all(target, read_at(self.storage, self._extra.offset + extra_offset + start, min(65536, copy - start)))
                old += add + seek
                diff_offset += add
                extra_offset += copy
            target.seek(0)
        finally:
            source.seek(position)
