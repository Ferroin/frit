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

    # Non-zero reserved bytes
    bad_res = bytearray(_build_dmk())
    bad_res[5] = 1
    p_res = tmp_path / 'bad_res.dmk'
    p_res.write_bytes(bytes(bad_res))
    assert MSXDiskDMK.file_match(p_res) is FormatMatch.BAD_STRUCTURE

    # Malformed IDAM pointer table (bit 14 set)
    bad_idam = bytearray(_build_dmk())
    bad_idam[16:18] = pack('<H', 0x4080)
    p_idam = tmp_path / 'bad_idam.dmk'
    p_idam.write_bytes(bytes(bad_idam))
    assert MSXDiskDMK.file_match(p_idam) is FormatMatch.BAD_STRUCTURE

    # Out-of-range IDAM offset (< 128)
    bad_off = bytearray(_build_dmk())
    bad_off[16:18] = pack('<H', 0x8010)
    p_off = tmp_path / 'bad_off.dmk'
    p_off.write_bytes(bytes(bad_off))
    assert MSXDiskDMK.file_match(p_off) is FormatMatch.BAD_STRUCTURE
