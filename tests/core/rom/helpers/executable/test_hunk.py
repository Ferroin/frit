# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for AmigaOS Hunk executable header parsing.

   The layout of HUNK_HEADER follows the AmigaDOS Manual: an optional list of resident library names as counts of
   longwords followed by the names, a zero terminator, the hunk table size, the first and last hunk numbers, and a
   size longword for each hunk whose top two bits give the memory type, with an extra longword of memory attributes
   for the extended memory type.'''

import struct

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.rom.helpers.executable.hunk import HUNK_HEADER_MAGIC
lazy from frit.core.rom.helpers.executable.hunk import HunkEntry, InvalidHunk, parse_hunk

if TYPE_CHECKING:
    from typing import Self

_HUNK_CODE = 0x3e9


def _build_hunk(
    *,
    libraries: tuple[bytes, ...] = (),
    table: tuple[int, int, int] | None = None,
    sizes: tuple[int, ...] = (0x10,),
    first_block: int = _HUNK_CODE,
) -> bytes:
    data = bytearray(HUNK_HEADER_MAGIC)
    for name in libraries:
        padded = name + bytes(-len(name) % 4 or 4)
        data += struct.pack('>I', len(padded) // 4) + padded
    data += struct.pack('>I', 0)
    data += struct.pack('>III', *(table or (len(sizes), 0, len(sizes) - 1)))
    for size in sizes:
        data += struct.pack('>I', size)
        if size >> 30 == 3:
            data += struct.pack('>I', 0x0001_0000)
    data += struct.pack('>I', first_block)
    return bytes(data)


class _FailingRead(BytesIO):
    '''A stream that fails to read, as a device error would.'''
    def read(self: Self, size: int | None = -1, /) -> bytes:
        raise OSError('read failed')


def test_parse_hunk_memory_types_and_libraries() -> None:
    '''Each hunk MUST report its size in bytes and the memory type from the top two bits of its size longword.'''
    sizes = (0x10, (1 << 30) | 0x20, (2 << 30) | 0x30, (3 << 30) | 0x40)
    stream = BytesIO(_build_hunk(libraries=(b'dos.library',), sizes=sizes))
    stream.seek(5)

    header = parse_hunk(stream)

    assert header.resident_libraries == ('dos.library',)
    assert (header.table_size, header.first_hunk, header.last_hunk) == (4, 0, 3)
    assert header.hunks == (
        HunkEntry(size=0x40, memory_type='Any'),
        HunkEntry(size=0x80, memory_type='Chip'),
        HunkEntry(size=0xc0, memory_type='Fast'),
        HunkEntry(size=0x100, memory_type='Extended'),
    )
    assert stream.tell() == 5


@pytest.mark.parametrize('data,message', (
    (HUNK_HEADER_MAGIC + bytes(15), 'too small'),
    (b'\x00\x00\x03\xf2' + bytes(28), 'magic'),
    (HUNK_HEADER_MAGIC + struct.pack('>I', 0x101) + bytes(28), 'resident library name'),
    (HUNK_HEADER_MAGIC + struct.pack('>I', 8) + bytes(28), 'resident library name'),
    (_build_hunk(table=(0, 0, 0)), 'table range'),
    (_build_hunk(table=(2, 1, 0)), 'table range'),
    (_build_hunk(table=(1, 0, 1)), 'table range'),
    (_build_hunk(table=(9, 0, 8)), 'past end of file'),
    (_build_hunk(first_block=0x3f2), 'not a valid executable hunk type'),
))
def test_parse_hunk_invalid(data: bytes, message: str) -> None:
    '''Headers that are truncated, have a wrong signature, or are inconsistent MUST be rejected with InvalidHunk.'''
    with pytest.raises(InvalidHunk, match=message):
        parse_hunk(BytesIO(data))


def test_parse_hunk_truncated_extended_attributes() -> None:
    '''A header that ends before the first hunk block, as the memory attributes of an extended hunk take its place,
       MUST be rejected with InvalidHunk.'''
    data = _build_hunk(sizes=((3 << 30) | 1,))
    with pytest.raises(InvalidHunk, match='Could not read'):
        parse_hunk(BytesIO(data[:-4]))


def test_parse_hunk_read_error() -> None:
    '''Read errors MUST be reported as InvalidHunk, and the stream position MUST be restored.'''
    stream = _FailingRead(_build_hunk())
    stream.seek(3)
    with pytest.raises(InvalidHunk, match='Could not read') as error:
        parse_hunk(stream)
    assert isinstance(error.value.__cause__, OSError)
    assert stream.tell() == 3
