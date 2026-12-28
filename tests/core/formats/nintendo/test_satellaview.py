# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Satellaview tests based on the BS-X header layout and SWC copier layout.

   https://wiki.superfamicom.org/bs-x-satellaview-header
   https://problemkaputt.de/fullsnes.htm#snescartcopierheaders

   Synthetic data is used because no suitably licensed homebrew pack is known.
'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import zlib

import pytest

lazy from frit.core.formats.nintendo.satellaview import Satellaview, SatellaviewHeader, SatellaviewRaw, SatellaviewSWC
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from pathlib import Path


def _pack(offset: int, copier: bool = False) -> bytes:
    '''Build a minimal pack with a downloaded-content header.'''
    data = bytearray(0x10000)
    data[offset:offset + 2] = b'ZZ'
    data[offset + 0x10:offset + 0x20] = 'テスト'.encode('shift_jis').ljust(16, b' ')
    data[offset + 0x20:offset + 0x24] = b'\x01\x00\x00\x00'
    data[offset + 0x26:offset + 0x2c] = bytes((0x60, 0x78, 0x21 if offset == 0xffb0 else 0x20, 0x20, 0x33, 0))
    if copier:
        header = bytearray(0x200)
        header[:2] = (len(data) // 0x2000).to_bytes(2, 'little')
        header[0x8:0xb] = b'\xaa\xbb\x04'
        return bytes(header + data)
    return bytes(data)


@pytest.mark.parametrize('offset', (0x7fb0, 0xffb0))
@pytest.mark.parametrize('copier', (False, True))
def test_pack(tmp_path: Path, offset: int, copier: bool) -> None:
    '''Both mappings and copier variants detect and expose metadata.'''
    path = tmp_path / 'test.bs'
    path.write_bytes(_pack(offset, copier))
    cls = SatellaviewSWC if copier else SatellaviewRaw
    assert cls.file_match(path) > FormatMatch.EXTENSION_MATCH
    assert Satellaview.file_match(path) > FormatMatch.EXTENSION_MATCH
    rom = cls(path)
    assert canonical_files(rom) == ({'.bs': _pack(offset)} if copier else None)
    header = rom.headers[SatellaviewHeader.META.name]
    assert header['Title'].value == 'テスト'
    assert header['Map Mode'].value == ('HiROM' if offset == 0xffb0 else 'LoROM')
    assert header['Month'].value == 6
    assert header['Day'].value == 15
    assert header['Block Allocation Flags'].value == 1
    assert header['ROM Speed'].value == 'Slow'
    assert header['Maker Code'].value == b'ZZ'
    assert header['Program Type'].value == 0
    assert header['Limited Starts'].value == 0
    assert header['Execution Type'].value == 0x20
    assert header['Version'].value == 0
    assert header['Checksum'].value == 0
    assert header['Checksum Complement'].value == 0
    # RetroAchievements hashes Satellaview packs as SNES ROMs, which rc_hash_snes() hashes without the 512 bytes past a
    # multiple of 8 KiB, and RetroArch's scanner CRCs the whole file.
    data = path.read_bytes()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data[0x200:] if copier else data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'


@pytest.mark.parametrize('month,day', ((0xff, 0xff), (0, 0), (0x10, 0x08), (0xc0, 0xf8)))
def test_dates(tmp_path: Path, month: int, day: int) -> None:
    '''Accept downloaded, uninitialized, and erased date fields.'''
    data = bytearray(_pack(0x7fb0))
    data[0x7fd6:0x7fd8] = bytes((month, day))
    data[0x7fda] = 0xff
    path = tmp_path / 'test.bs'
    path.write_bytes(data)
    assert SatellaviewRaw.file_match(path) > FormatMatch.EXTENSION_MATCH
    header = SatellaviewRaw(path).headers[SatellaviewHeader.META.name]
    assert header['Month'].value == (None if month in (0, 0xff) else month >> 4)
    assert header['Day'].value == (None if day in (0, 0xff) else day >> 3)


@pytest.mark.parametrize('offset,value', ((0x7fda, 0), (0x7fd8, 0x21), (0x7fd6, 0xd0), (0x7fd7, 1), (0x7fd9, 0x40)))
def test_bad_header(tmp_path: Path, offset: int, value: int) -> None:
    '''Reject invalid markers, mappings, dates, and execution areas.'''
    data = bytearray(_pack(0x7fb0))
    data[offset] = value
    path = tmp_path / 'test.bs'
    path.write_bytes(data)
    assert SatellaviewRaw.file_match(path) <= FormatMatch.EXTENSION_MATCH


def test_damaged_title(tmp_path: Path) -> None:
    '''A damaged Shift-JIS title does not prevent metadata inspection.'''
    data = bytearray(_pack(0x7fb0))
    data[0x7fc0:0x7fd0] = b'\x81' + b'\x00' * 15
    path = tmp_path / 'test.bs'
    path.write_bytes(data)
    assert SatellaviewRaw(path).headers[SatellaviewHeader.META.name]['Title'].value == '\ufffd'


@pytest.mark.parametrize('size', (0x7fff, 0x8001, 0x402000))
def test_size_constraints(tmp_path: Path, size: int) -> None:
    '''Reject truncated, unaligned, and oversized dumps.'''
    path = tmp_path / 'test.bs'
    path.write_bytes((_pack(0x7fb0) + bytes(max(0, size - 0x10000)))[:size])
    assert SatellaviewRaw.file_match(path) <= FormatMatch.EXTENSION_MATCH


def test_conversion(tmp_path: Path) -> None:
    '''Removing a copier header preserves every byte of the memory pack.'''
    source = tmp_path / 'source.bs'
    target = tmp_path / 'target.bs'
    source.write_bytes(_pack(0x7fb0, True))
    SatellaviewRaw.convert(SatellaviewSWC(source), target)
    assert target.read_bytes() == _pack(0x7fb0)


def test_fastrom(tmp_path: Path) -> None:
    '''The speed nibble is independent of LoROM/HiROM mapping.'''
    data = bytearray(_pack(0x7fb0))
    data[0x7fd8] = 0x30
    path = tmp_path / 'test.bs'
    path.write_bytes(data)
    assert SatellaviewRaw(path).headers[SatellaviewHeader.META.name]['ROM Speed'].value == 'Fast'
