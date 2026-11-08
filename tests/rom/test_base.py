# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for ROM byte-size constraints, including copier-header alignment offsets, and ROM file wrappers.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.rom.base',
    'frit.rom.exceptions',
    'io',
    'pytest',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING, cast

import pytest

from frit.rom.base import FileSizeConstraint, ROMFile, ROMFileRegion
from frit.rom.exceptions import ROMTooSmall

if TYPE_CHECKING:
    from typing import Final


@pytest.mark.parametrize('value, expected', (
    (0x200, True),
    (0x2200, True),
    (0x4200, True),
    (0x2000, False),
    (0x201, False),
    (0, False),
    (-1, False),
    (0x6200, False),
    ('0x2200', False),
    (None, False),
))
def test_file_size_alignment_offset(value: int | str | None, expected: bool) -> None:
    '''Constraints MUST apply alignment to payload size while checking bounds on total file size.'''
    constraint = FileSizeConstraint(minimum=0x200, maximum=0x4200, alignment=0x2000, alignment_offset=0x200)
    assert (value in constraint) is expected


@pytest.mark.parametrize('value, expected', ((0, True), (0x2000, True), (0x4000, True), (0x200, False)))
def test_file_size_without_offset(value: int, expected: bool) -> None:
    '''An omitted alignment offset MUST preserve ordinary size alignment.'''
    constraint = FileSizeConstraint(minimum=0, maximum=0x4000, alignment=0x2000)
    assert (value in constraint) is expected


DATA: Final = bytes(range(0x40))


def region(start: int = 0x10, size: int = 0x10) -> ROMFileRegion:
    return ROMFileRegion(file=BytesIO(DATA), name='region', start=start, size=size)


@pytest.mark.parametrize('size', (-1, None))
def test_region_read_all(size: int | None) -> None:
    '''Unbounded reads MUST stop at the end of the region.'''
    part = region()
    assert part.read(cast(int, size)) == DATA[0x10:0x20]
    assert part.tell() == 0x10
    assert part.read() == b''


def test_region_bounded_reads() -> None:
    '''Sized reads MUST NOT extend past the region, including after seeking past its end.'''
    part = region()
    part.seek(0xc)
    assert part.read(8) == DATA[0x1c:0x20]
    assert part.tell() == 0x10
    assert part.read(1) == b''
    assert part.seek(0x20) == 0x20
    assert part.read() == b''
    assert part.read(4) == b''
    assert part.tell() == 0x20
    part.seek(0)
    assert part.read(0) == b''
    assert part.read(2) == DATA[0x10:0x12]


def test_region_truncated() -> None:
    '''A region extending past the end of the file MUST end with the file.'''
    part = region(0x38, 0x10)
    assert part.size == 8
    assert part.read() == DATA[0x38:]

    with pytest.raises(ROMTooSmall):
        region(0x40, 1)


def test_region_seek() -> None:
    '''Seeks MUST support every origin and reject negative positions without moving.'''
    part = region()
    assert part.seek(4) == 4
    assert part.seek(2, 1) == 6
    assert part.seek(-4, 2) == 0xc
    assert part.read() == DATA[0x1c:0x20]

    for offset, whence in ((-1, 0), (-0x11, 1), (-0x11, 2)):
        with pytest.raises(ValueError):
            part.seek(offset, whence)

        assert part.tell() == 0x10

    with pytest.raises(ValueError):
        part.seek(0, 3)


@pytest.mark.parametrize('start, size', ((-1, 4), (0, -1)))
def test_region_invalid(start: int, size: int) -> None:
    '''Negative region bounds MUST be rejected.'''
    with pytest.raises(ValueError):
        region(start, size)


def test_region_preserves_position() -> None:
    '''Construction MUST NOT move the underlying file.'''
    stream = BytesIO(DATA)
    stream.seek(5)
    part = ROMFileRegion(file=stream, name='header', start=0, size=0x10)
    assert stream.tell() == 5
    assert part.name == 'header'
    assert part.size == 0x10


def test_file_seek() -> None:
    '''ROMFile seeks MUST support every origin and reject negative positions without moving.'''
    part = ROMFile(file=BytesIO(DATA), name='file')
    assert part.seek(4) == 4
    assert part.seek(2, 1) == 6
    assert part.seek(-4, 2) == 0x3c
    assert part.read() == DATA[0x3c:]
    assert part.seek(0x50) == 0x50
    assert part.read() == b''

    for offset, whence in ((-1, 0), (-0x51, 1), (-0x41, 2)):
        with pytest.raises(ValueError):
            part.seek(offset, whence)

        assert part.tell() == 0x50

    with pytest.raises(ValueError):
        part.seek(0, 3)

    part.seek(0)
    assert part.read(2) == DATA[:2]


def test_file_preserves_position() -> None:
    '''ROMFile construction MUST NOT move the underlying file.'''
    stream = BytesIO(DATA)
    stream.seek(5)
    part = ROMFile(file=stream, name='file')
    assert stream.tell() == 5
    assert part.name == 'file'
    assert part.size == len(DATA)
    assert part.tell() == 0
