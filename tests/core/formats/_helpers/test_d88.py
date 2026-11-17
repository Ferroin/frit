# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the D88 container parser, using the layout documented in d88image.py.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._helpers.d88',
    'io',
    'pytest',
    'tests.core.formats._helpers.d88image',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats._helpers.d88 import MEDIA_2D, MEDIA_2HD, read_d88

from .d88image import HEADER, d88, sector

if TYPE_CHECKING:
    from typing import Final


def test_single_disk() -> None:
    '''Disk headers and sectors MUST be parsed, with missing tracks left empty.'''
    track = sector(0, 0, 1, b'a' * 256, count=2) + sector(0, 0, 2, b'b' * 256, count=2, deleted=True)
    image = d88((track, None, track), name=b'GAME DISK 1', media=MEDIA_2HD, protect=0x10)
    (disk,) = read_d88(BytesIO(image))
    assert (disk.name, disk.media_name, disk.write_protected, disk.sides, disk.size, disk.offset) == \
        ('GAME DISK 1', '2HD', True, 2, len(image), 0)
    assert [len(t) for t in disk.tracks] == [2, 0, 2]
    first = disk.tracks[0][1]
    assert (first.record, first.size, first.deleted, first.size_code) == (2, 256, True, 1)
    stream = disk.stream(BytesIO(image), 3, 256)
    assert stream.read(256 * 3) == b'a' * 256 + b'b' * 256 + bytes(256)
    assert stream.read(256 * 3) == bytes(256 * 3)


def test_multiple_disks_and_short_table() -> None:
    '''Several disks in one file, and track tables shorter than 164 entries, MUST be supported.'''
    one = d88((sector(0, 0, 1, b'x', count=1),), name=b'ONE', table=160)
    two = d88((sector(0, 0, 1, b'y', count=1),), name=b'TWO', media=0x30)
    disks = read_d88(BytesIO(one + two))
    assert [(d.name, d.offset, d.sides) for d in disks] == [('ONE', 0, 2), ('TWO', len(one), 1)]


def test_short_sector_data() -> None:
    '''Sectors with less data than their size MUST be padded with zeros in streams.'''
    image = d88((sector(0, 0, 1, b'abc', count=1),))
    (disk,) = read_d88(BytesIO(image))
    assert disk.stream(BytesIO(image), 1, 8).read() == b'abc' + bytes(5)


@pytest.mark.parametrize('offset, value', ((0x1a, 1), (0x1b, 0x50), (0x1c, 0xff), (0x1f, 0xff)))
def test_invalid_header(offset: int, value: int) -> None:
    '''Invalid protection flags, media types, and sizes MUST be rejected.'''
    image = bytearray(d88((sector(0, 0, 1, b'x', count=1),), media=MEDIA_2D))
    image[offset] = value
    with pytest.raises(ValueError):
        read_d88(BytesIO(bytes(image)))


@pytest.mark.parametrize('first', (0x10, 0x23))
def test_invalid_track_table(first: int) -> None:
    '''Track offsets pointing inside the header fields or the track table itself MUST be rejected.'''
    image = bytearray(d88((sector(0, 0, 1, b'x', count=1),)))
    image[0x20:0x24] = first.to_bytes(4, 'little')
    with pytest.raises(ValueError):
        read_d88(BytesIO(bytes(image)))


@pytest.mark.parametrize('cut', (4, 0x18))
def test_sector_outside_disk(cut: int) -> None:
    '''Sectors extending past the end of the disk MUST be rejected.'''
    image = bytearray(d88((sector(0, 0, 1, b'x' * 16, count=2) + sector(0, 0, 2, b'y' * 16, count=2),)))
    del image[-cut:]
    image[0x1c:0x20] = len(image).to_bytes(4, 'little')
    with pytest.raises(ValueError):
        read_d88(BytesIO(bytes(image)))


def test_truncated_and_empty() -> None:
    '''Truncated headers and empty files MUST be rejected.'''
    with pytest.raises(ValueError):
        read_d88(BytesIO(bytes(HEADER - 1)))
    with pytest.raises(ValueError):
        read_d88(BytesIO(b''))


def test_sector_without_data() -> None:
    '''Sectors recorded without data MUST read as zeros.'''
    image = d88((sector(0, 0, 1, b'', count=1),))
    (disk,) = read_d88(BytesIO(image))
    assert disk.stream(BytesIO(image), 1, 4).read() == bytes(4)
