# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for MSX DMK floppy disk images.'''

from typing import TYPE_CHECKING
lazy from struct import pack

from frit.core.formats.microsoft.msx import MSXDiskDMK, MSXDiskDMKHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def _build_dmk(*, tracks: int = 2, sides: int = 2, track_length: int = 0x100, wp: int = 0x00) -> bytes:
    flags = 0x10 if sides == 1 else 0x00
    header = pack('<BBHB7sI', wp, tracks, track_length, flags, bytes(7), 0)
    track = bytearray(track_length)
    # Two valid double-density IDAM offsets (bit 15 set) in ascending order.
    track[0:4] = pack('<2H', 0x8000 | 0x80, 0x8000 | 0xc0)
    return header + bytes(track) * (tracks * sides)


def test_msx_dmk(tmp_path: Path) -> None:
    data = _build_dmk(tracks=2, sides=2, track_length=0x100, wp=0xff)
    path = tmp_path / 'disk.dmk'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(MSXDiskDMK, FormatMatch.FULL_MATCH)]
    rom = MSXDiskDMK(path)
    check_ids(rom, data)
    header = rom.headers[MSXDiskDMKHeader.META.name]
    assert header['Write Protected'].value is True
    assert header['Tracks'].value == 2
    assert header['Sides'].value == 2
    assert header['Track Length'].value == 0x100
    assert rom['data'].read() == data


def test_msx_dmk_rejects_bad_size(tmp_path: Path) -> None:
    path = tmp_path / 'short.dmk'
    path.write_bytes(_build_dmk()[:-4])
    assert MSXDiskDMK.file_match(path) == FormatMatch.BAD_STRUCTURE
