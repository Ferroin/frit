# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Atari ST ROM formats.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.atari import ATARI_ST, ATARI_ST_CART, AtariSTCartRaw, AtariSTCartSTC
from frit.core.rom.base import ROMMedia
from frit.core.types.format import FormatMatch, InvalidFormat
from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _make_raw_cart(magic: bytes = b'\xab\xcd\xef\x42', size: int = 0x1000) -> bytes:
    '''Build a synthetic Atari ST raw cartridge ROM image.'''
    assert size >= len(magic)
    return magic + bytes((i * 17) & 0xff for i in range(size - len(magic)))


def test_st_cart_raw_application(tmp_path: Path) -> None:
    '''Application cartridges (0xABCDEF42) are detected, read, and hashed.'''
    data = _make_raw_cart(b'\xab\xcd\xef\x42', 0x4000)
    path = tmp_path / 'app.rom'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST_CART.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH

    rom = AtariSTCartRaw(path)
    assert rom.media == ROMMedia.CARTRIDGE
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Application'
    check_ids(rom, data)


def test_st_cart_raw_diagnostic(tmp_path: Path) -> None:
    '''Diagnostic cartridges (0xFA52235F) are detected and report Diagnostic type.'''
    data = _make_raw_cart(b'\xfa\x52\x23\x5f', 0x20000)
    path = tmp_path / 'diag.img'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is FormatMatch.FULL_MATCH

    rom = AtariSTCartRaw(path)
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Diagnostic'
    check_ids(rom, data)


def test_st_cart_raw_min_size_and_structure_match(tmp_path: Path) -> None:
    '''Minimum size (40 bytes) matches; unknown extension yields STRUCTURE_MATCH.'''
    data = _make_raw_cart(b'\xab\xcd\xef\x42', 40)
    path = tmp_path / 'tiny.bin'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is FormatMatch.STRUCTURE_MATCH
    assert AtariSTCartRaw.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize(('data', 'expected'), (
    (_make_raw_cart(b'\xab\xcd\xef\x42', 39), FormatMatch.INVALID),
    (_make_raw_cart(b'\xab\xcd\xef\x42', 0x20001), FormatMatch.INVALID),
    (b'\x00\x00\x00\x00' + b'\x00' * 60, FormatMatch.BAD_STRUCTURE),
))
def test_st_cart_raw_rejects_invalid(tmp_path: Path, data: bytes, expected: FormatMatch) -> None:
    '''Cartridges with invalid size or magic are rejected.'''
    path = tmp_path / 'bad.rom'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is expected
    if expected is FormatMatch.BAD_STRUCTURE:
        with pytest.raises(InvalidFormat):
            AtariSTCartRaw(path)


def test_st_cart_stc_valid(tmp_path: Path) -> None:
    '''128 KiB STC cartridges with 4-byte prefix match and expose payload without header.'''
    payload = _make_raw_cart(b'\xab\xcd\xef\x42', 0x20000)
    data = b'\x00\x00\x00\x00' + payload
    path = tmp_path / 'app.stc'
    path.write_bytes(data)

    assert AtariSTCartSTC.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST_CART.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH

    rom = AtariSTCartSTC(path)
    assert rom.media == ROMMedia.CARTRIDGE
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Application'
    rom['data'].seek(0)
    assert rom['data'].read() == payload
    check_ids(rom, data)


def test_st_cart_stc_diagnostic(tmp_path: Path) -> None:
    '''Diagnostic STC cartridges report Diagnostic type.'''
    payload = _make_raw_cart(b'\xfa\x52\x23\x5f', 0x20000)
    data = b'\xde\xad\xbe\xef' + payload
    path = tmp_path / 'diag.stc'
    path.write_bytes(data)

    assert AtariSTCartSTC.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTCartSTC(path)
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Diagnostic'
    check_ids(rom, data)


@pytest.mark.parametrize(('data', 'expected'), (
    (b'\x00\x00\x00\x00' + _make_raw_cart(b'\xab\xcd\xef\x42', 0x10000), FormatMatch.INVALID),
    (b'\x00\x00\x00\x00' + _make_raw_cart(b'\xab\xcd\xef\x42', 0x20001), FormatMatch.INVALID),
    (b'\x00\x00\x00\x00' + b'\x00' * 0x20000, FormatMatch.BAD_STRUCTURE),
))
def test_st_cart_stc_rejects_invalid(tmp_path: Path, data: bytes, expected: FormatMatch) -> None:
    '''STC cartridges with wrong size or missing cartridge magic are rejected.'''
    path = tmp_path / 'bad.stc'
    path.write_bytes(data)

    assert AtariSTCartSTC.file_match(path) is expected
    if expected is FormatMatch.BAD_STRUCTURE:
        with pytest.raises(InvalidFormat):
            AtariSTCartSTC(path)


def test_st_cart_stc_to_raw_conversion(tmp_path: Path) -> None:
    '''STC cartridges convert losslessly to raw 128 KiB cartridge dumps.'''
    payload = _make_raw_cart(b'\xab\xcd\xef\x42', 0x20000)
    src = tmp_path / 'app.stc'
    src.write_bytes(b'\x12\x34\x56\x78' + payload)
    dst = tmp_path / 'app.rom'

    rom = AtariSTCartSTC(src)
    AtariSTCartRaw.convert(rom, dst)

    assert dst.read_bytes() == payload
    assert AtariSTCartRaw.file_match(dst) is FormatMatch.FULL_MATCH
