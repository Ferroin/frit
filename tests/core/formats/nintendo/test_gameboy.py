# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.nintendo.gameboy'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import zlib

lazy from io import BytesIO

import pytest

from frit.core.formats.nintendo import gameboy as gb
lazy import frit.core.formats.nintendo.gameboy as format_module

lazy from frit.core.file import file_source, open_file
lazy from frit.core.formats.nintendo.gameboy import GameBoy, GameBoyCGBSupported, GameBoyCGBUnsupported, GameBoyColor
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.rom.flat import FlatROM
    from tests.core.formats.conftest import HeaderFactory

CGB_UNSUPPORTED_ROMS: Final = (
    'synthetic-dmg.gb',
)

CGB_SUPPORTED_ROMS: Final = (
    'gb240p.gb',
)

GB_ROMS: Final = tuple(CGB_UNSUPPORTED_ROMS + CGB_SUPPORTED_ROMS)


@pytest.mark.romtest
@pytest.mark.parametrize('n', GB_ROMS)
def test_GameBoy_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoy.file_match() identifies valid ROMs.'''
    assert GameBoy.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', GB_ROMS)
def test_GameBoy_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoy ROM instances works.'''
    GameBoy(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', CGB_SUPPORTED_ROMS)
def test_GameBoyCGBSupported_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoyCGBSupported.file_match() identifies valid ROMs.'''
    assert GameBoyCGBSupported.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', CGB_SUPPORTED_ROMS)
def test_GameBoyCGBSupported_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoyCGBSupported ROM instances works and that their IDs match rcheevos and RetroArch.'''
    path = get_test_data(n)
    rom = GameBoyCGBSupported(path)
    data = path.read_bytes()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'


@pytest.mark.romtest
@pytest.mark.parametrize('n', CGB_UNSUPPORTED_ROMS)
def test_GameBoyCGBUnsupported_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoyCGBUnsupported.file_match() identifies valid ROMs.'''
    assert GameBoyCGBUnsupported.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', CGB_UNSUPPORTED_ROMS)
def test_GameBoyCGBUnsupported_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoyCGBUnsupported ROM instances works and that their IDs match rcheevos and RetroArch.'''
    path = get_test_data(n)
    rom = GameBoyCGBUnsupported(path)
    data = path.read_bytes()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'


GBC_ROMS: Final = (
    'synthetic-cgb.gbc',
)


@pytest.mark.romtest
@pytest.mark.parametrize(('name', 'n'), [
    ('GameBoyCGBUnsupported', 'gb240p.gb'),
    ('GameBoyCGBUnsupported', 'synthetic-cgb.gbc'),
    ('GameBoyCGBSupported', 'synthetic-dmg.gb'),
    ('GameBoyColor', 'synthetic-dmg.gb'),
    ('GameBoyColor', 'gb240p.gb'),
])
def test_cgb_flag_mismatch(name: str, n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Each Game Boy format MUST reject ROMs whose CGB flag belongs to another one.'''
    cls: type[FlatROM] = getattr(gb, name)
    assert cls.file_match(get_test_data(n)) <= FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', GBC_ROMS)
def test_GameBoyColor_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoyColor.file_match() identifies valid ROMs.'''
    assert GameBoyColor.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', GBC_ROMS)
def test_GameBoyColor_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoyColor ROM instances works and that their IDs match rcheevos and RetroArch.'''
    path = get_test_data(n)
    rom = GameBoyColor(path)
    data = path.read_bytes()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'


def test_public_format_alias() -> None:
    '''Original imports MUST resolve to the same registered format.'''
    assert format_module.GameBoy is format_module.GAME_BOY
    with pytest.raises(AttributeError, match='has no attribute'):
        getattr(format_module, 'missing_format')


# Encoding tables and checksum boundaries: Pan Docs, The Cartridge Header.
# https://gbdev.io/pandocs/The_Cartridge_Header.html
@pytest.mark.parametrize('flag, expected', (
    (128, 'Supported'),
    (192, 'CGB Only'),
    (0, 'Unsupported'),
    (32, 'Unsupported'),
    (126, 'Unsupported'),
    (1, 'Unknown'),
))
def test_cgb_flags(flag: int, expected: str, header_factory: HeaderFactory) -> None:
    '''CGB flags MUST distinguish original, enhanced, exclusive, and unknown modes.'''
    assert str(gb._gb_parse_cgb_flag(header_factory(frozendict({'CGB': flag})))) == expected


@pytest.mark.parametrize('flag, title, manufacturer, expected', (
    (0, b'GAME', b'ABCD', 'GAMEABCD'),
    (128, b'GAME', b'ABCD', 'GAMEABCD'),
    (192, b'GAME', b'\x00\x00\x00\x00', 'GAME'),
    (255, b'GAME', b'ABCD', 'GAMEABCD'),
    (255, b'GAME', b'\xffABC', 'GAME'),
))
def test_title_compatibility(flag: int, title: bytes, manufacturer: bytes, expected: str, header_factory: HeaderFactory) -> None:
    '''Legacy titles MUST retain the existing fallback for ambiguous manufacturer bytes.'''
    header = header_factory(frozendict({'CGB': flag, 'Game Title': title, 'Manufacturer Code': manufacturer}))
    assert gb._gb_parse_game_title(header) == expected


def test_invalid_cgb_title(header_factory: HeaderFactory) -> None:
    '''Malformed non-ASCII title bytes MUST propagate a decoding error after fallback.'''
    header = header_factory(frozendict({'CGB': 0x80, 'Game Title': b'\xff', 'Manufacturer Code': b'ABCD'}))
    with pytest.raises(UnicodeDecodeError):
        gb._gb_parse_game_title(header)


@pytest.mark.parametrize('flag, manufacturer, expected', (
    (128, b'AB12', 'AB12'),
    (0, b'AB12', '41423132'),
    (128, b'\x00\x00\x00\x01', '00000001'),
))
def test_manufacturer_code(flag: int, manufacturer: bytes, expected: str, header_factory: HeaderFactory) -> None:
    '''Manufacturer strings MUST be recognized only for CGB-compatible headers.'''
    header = header_factory(frozendict({'CGB': flag, 'Manufacturer Code': manufacturer}))
    assert gb._gb_parse_manufacturer_code(header) == expected


@pytest.mark.parametrize('code, expected', (
    (0, 'ROM Only'),
    (1, 'MBC1'),
    (2, 'MBC1+RAM'),
    (3, 'MBC1+RAM+Battery'),
    (5, 'MBC2'),
    (6, 'MBC2+Battery'),
    (8, 'ROM+RAM'),
    (9, 'ROM+RAM+Battery'),
    (11, 'MMM01'),
    (12, 'MMM01+RAM'),
    (13, 'MMM01+RAM+Battery'),
    (15, 'MBC3+Battery+RTC'),
    (16, 'MBC3+RAM+Battery+RTC'),
    (17, 'MBC3'),
    (18, 'MBC3+RAM'),
    (19, 'MBC3+RAM+Battery'),
    (25, 'MBC5'),
    (26, 'MBC5+RAM'),
    (27, 'MBC5+RAM+Battery'),
    (28, 'MBC5+Rumble'),
    (29, 'MBC5+RAM+Rumble'),
    (30, 'MBC5+RAM+Battery+Rumble'),
    (32, 'MBC6'),
    (34, 'MBC7+RAM+Battery+Rumble+Sensor'),
    (190, 'Bung Multicart'),
    (252, 'Pocket Camera'),
    (253, 'Bandai TAMA5'),
    (254, 'HuC3'),
    (255, 'HuC1+RAM+Battery'),
    (4, 'Unknown'),
))
def test_cartridge_codes(code: int, expected: str, header_factory: HeaderFactory) -> None:
    '''Cartridge type codes MUST decode to the documented mapper and attached hardware.'''
    header = header_factory(frozendict({'Cartridge Type': code}), raw=b'\0' * 0x50)
    assert set(str(gb._gb_parse_cart_type(header)).split('+')) == set(expected.split('+'))


@pytest.mark.parametrize('code, marker, expected', (
    (0, 0, 'Wisdom Tree'),
    (27, 225, 'EMS Multicart'),
    (192, 209, 'Wisdom Tree'),
    (192, 0, 'Unknown'),
))
def test_unlicensed_cartridge_compatibility(code: int, marker: int, expected: str, header_factory: HeaderFactory) -> None:
    '''Undocumented mapper heuristics MUST preserve existing recognition of unlicensed dumps.'''
    raw = bytearray(0x50)
    raw[0x34:0x3f] = b'WISDOM TREE'
    raw[0x4a] = marker
    assert str(gb._gb_parse_cart_type(header_factory(frozendict({'Cartridge Type': code}), raw=bytes(raw)))) == expected


@pytest.mark.parametrize('code, expected', ((0, 0), (1, 2048), (2, 8192), (3, 32768), (4, 131072), (5, 65536), (255, 0)))
def test_ram_sizes(code: int, expected: int, header_factory: HeaderFactory) -> None:
    '''RAM size codes MUST preserve their byte counts, including the nonmonotonic final codes.'''
    assert gb._gb_parse_ram_size(header_factory(frozendict({'RAM Size': code}))) == expected


@pytest.mark.parametrize('destination, expected', ((0, gb.GBDestination.JAPAN), (1, gb.GBDestination.OVERSEAS)))
def test_destination(destination: int, expected: gb.GBDestination, header_factory: HeaderFactory) -> None:
    '''The destination flag MUST distinguish domestic and overseas cartridges.'''
    assert gb._gb_parse_dest_code(header_factory(frozendict({'Destination Code': destination}))) == expected


@pytest.mark.parametrize('valid', (False, True))
def test_checksum_and_size_validation(valid: bool, header_factory: HeaderFactory) -> None:
    '''Header and global checksums MUST include precisely their documented regions.'''
    raw = b'\0' * 0x50
    header = header_factory(frozendict(), raw=raw)
    assert gb.gb_header_checksum(raw) == 0xe7
    expected_header = '' if valid else 'Invalid header checksum (expected: 0x00, actual: 0xe7)'
    assert gb._gb_validate_header_checksum(0xe7 if valid else 0, header, BytesIO()) == (valid, expected_header)
    data = bytearray(0x200)
    data[0x14d] = 7
    data[0x14e:0x150] = b'\xff\xff'
    stream = BytesIO(data)
    stream.seek(0x3)
    assert gb.gb_cart_checksum(stream) == 7
    assert stream.tell() == 0x3
    expected_cart = '' if valid else 'Invalid cartridge checksum (expected: 0x0000, actual: 0x0007)'
    assert gb._gb_validate_cart_checksum(7 if valid else 0, header, stream) == (valid, expected_cart)
    assert gb._gb_validate_rom_size(len(data) if valid else 1, header, stream)[0] is valid


def test_cartridge_flag_labels() -> None:
    '''Each public cartridge flag MUST have a readable label.'''
    for flag in gb.GBCartType:
        assert str(flag)


def test_color_format_rejects_original_cartridge(get_test_data: Callable[[str], Path]) -> None:
    '''A valid original-only cartridge MUST NOT match the color-only format.'''
    assert GameBoyColor.file_match(get_test_data('synthetic-dmg.gb')) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('size, expected', (
    (32 * 1024, True),
    (1024 * 1024, True),
    (2 * 1024 * 1024, True),
    (4 * 1024 * 1024, True),
    (8 * 1024 * 1024, True),
    (8 * 1024 * 1024 + 1, False),
    (16 * 1024 * 1024, False),
))
def test_cartridge_size_limit(size: int, expected: bool) -> None:
    '''Cartridge dumps up to 8 MiB, the largest commercially released Game Boy or Game Boy Color size, MUST be accepted.'''
    assert (size in gb.GB_CART_SIZE) is expected


def test_cart_checksum_cached_by_source(tmp_path: Path) -> None:
    '''Cartridge checksums MUST be cached for files from open_file(), and never for other file objects.'''
    data = bytearray(0x8000)
    data[0x100] = 5
    data[0x14e:0x150] = b'\xff\xff'
    path = tmp_path / 'game.gb'
    path.write_bytes(data)

    with open_file(path) as first:
        source = file_source(first.file)
        assert source is not None
        assert gb.gb_cart_checksum(first.file) == 5
        assert gb._GB_CART_CHECKSUM_CACHE[source] == 5
        gb._GB_CART_CHECKSUM_CACHE[source] = 0x1234

    with open_file(path) as second:
        assert gb.gb_cart_checksum(second.file) == 0x1234

    del gb._GB_CART_CHECKSUM_CACHE[source]
    size = len(gb._GB_CART_CHECKSUM_CACHE)
    assert gb.gb_cart_checksum(BytesIO(bytes(data))) == 5
    assert len(gb._GB_CART_CHECKSUM_CACHE) == size
