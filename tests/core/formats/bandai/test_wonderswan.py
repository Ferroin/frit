# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''WonderSwan and WonderSwan Color cartridges end with a 16 byte header.

   Location and layout of the header, the bits that the console requires to be zero, and the values of the
   ROM size, save type, and mapper fields:
   https://ws.nesdev.org/wiki/ROM_header

   That documentation does not give the byte order of the checksum, which is little-endian in every commercial
   cartridge, as is the rest of the header. The choice between the two consoles for files with neither of
   their extensions, and the handling of ROM sizes that disagree with the file, are not documented properties
   of the format, so their tests are based on the implementation.

   RetroAchievements identifies cartridges by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from frit.core.formats.bandai import WonderSwan, WonderSwanColor, WonderSwanHeader
from frit.core.types.format import FormatMatch
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.core.rom.flat import FlatROM

_BANK_SIZE: Final = 0x1_0000
_HEADER_NAME: Final = WonderSwanHeader.META.name


def _build_rom(
    *,
    size: int = 2 * _BANK_SIZE,
    opcode: int = 0xea,
    offset: int = 0x0040,
    segment: int = 0xf000,
    maintenance: int = 0x00,
    publisher: int = 0x01,
    color: int = 0x00,
    game_id: int = 0x23,
    version: int = 0x00,
    rom_size: int = 0x00,
    save_type: int = 0x00,
    flags: int = 0x04,
    mapper: int = 0x00,
    checksum: int | None = None,
) -> bytes:
    '''Build a synthetic ROM from the documented layout of the header, with a correct checksum unless one is given.'''
    data = bytearray(index * 7 % 251 for index in range(size))
    data[-0x10] = opcode
    data[-0xf:-0xd] = offset.to_bytes(2, 'little')
    data[-0xd:-0xb] = segment.to_bytes(2, 'little')
    data[-0xb:-0x2] = bytes((maintenance, publisher, color, game_id, version, rom_size, save_type, flags, mapper))
    data[-0x2:] = ((sum(data[:-2]) & 0xffff) if checksum is None else checksum).to_bytes(2, 'little')

    return bytes(data)


def test_header_fields() -> None:
    '''Every field MUST be read from its documented offset in the last 16 bytes of the ROM.'''
    data = _build_rom(
        offset=0x1234, segment=0x4000, maintenance=0x80, publisher=0x28, color=0x01, game_id=0x1b, version=0x82,
        rom_size=0x00, save_type=0x10, flags=0x09, mapper=0x01,
    )
    header = WonderSwanHeader(BytesIO(data))
    assert header.offset == len(data) - 0x10
    assert header.raw == data[-0x10:]
    assert header['Entry Point'].value == '4000:1234'
    assert header['Maintenance'].value == 0x80
    assert header['Publisher ID'].value == 0x28
    assert header['Color Support'].value is True
    assert header['Game ID'].value == 0x1b
    assert header['Game Version'].value == 0x02
    assert header['Internal EEPROM Write Protection'].value is False
    assert header['ROM Size'].value == 0x2_0000
    assert header['ROM Size'].valid is True
    assert header['Save Type'].value == 'EEPROM (1 Kbit)'
    assert header['Orientation'].value == 'Vertical'
    assert header['ROM Bus Width'].value == 8
    assert header['ROM Wait State'].value is True
    assert header['Mapper'].value == 'Bandai 2003'
    assert header['Checksum'].value == sum(data[:-2]) & 0xffff
    assert header['Checksum'].valid is True


def test_header_flag_defaults() -> None:
    '''Cleared flag bits MUST be reported with their documented meaning.'''
    header = WonderSwanHeader(BytesIO(_build_rom(color=0x00, version=0x05, flags=0x04)))
    assert header['Color Support'].value is False
    assert header['Game Version'].value == 0x05
    assert header['Internal EEPROM Write Protection'].value is True
    assert header['Orientation'].value == 'Horizontal'
    assert header['ROM Bus Width'].value == 16
    assert header['ROM Wait State'].value is False
    assert header['Mapper'].value == 'Bandai 2001'


@pytest.mark.parametrize('code, size', (
    (0x00, 0x2_0000),
    (0x01, 0x4_0000),
    (0x02, 0x8_0000),
    (0x03, 0x10_0000),
    (0x04, 0x20_0000),
    (0x05, 0x30_0000),
    (0x06, 0x40_0000),
    (0x07, 0x60_0000),
    (0x08, 0x80_0000),
    (0x09, 0x100_0000),
    (0x0a, 0x200_0000),
    (0x0b, 0x400_0000),
    (0x0c, None),
    (0xff, None),
))
def test_rom_sizes(code: int, size: int | None) -> None:
    '''ROM size values MUST map to their documented sizes, and other values to no size.'''
    assert WonderSwanHeader(BytesIO(_build_rom(rom_size=code)))['ROM Size'].value == size


@pytest.mark.parametrize('code, expected', (
    (0x00, 'None'),
    (0x01, 'SRAM (256 Kbit)'),
    (0x02, 'SRAM (256 Kbit)'),
    (0x03, 'SRAM (1 Mbit)'),
    (0x04, 'SRAM (2 Mbit)'),
    (0x05, 'SRAM (4 Mbit)'),
    (0x10, 'EEPROM (1 Kbit)'),
    (0x20, 'EEPROM (16 Kbit)'),
    (0x50, 'EEPROM (8 Kbit)'),
    (0x06, 'Unknown (0x06)'),
))
def test_save_types(code: int, expected: str) -> None:
    '''Save type values MUST map to their documented types and sizes.'''
    assert WonderSwanHeader(BytesIO(_build_rom(save_type=code)))['Save Type'].value == expected


@pytest.mark.parametrize('ext, mono, color', (
    ('.ws', FormatMatch.FULL_MATCH, FormatMatch.NO_MATCH),
    ('.wsc', FormatMatch.NO_MATCH, FormatMatch.FULL_MATCH),
))
@pytest.mark.parametrize('flag', (0x00, 0x01))
def test_detection_by_extension(ext: str, mono: FormatMatch, color: FormatMatch, flag: int, tmp_path: Path) -> None:
    '''A file with the extension of either console MUST be for that console, whatever its color flag is.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(color=flag))
    assert WonderSwan.file_match(path) == mono
    assert WonderSwanColor.file_match(path) == color
    expected = WonderSwan if ext == '.ws' else WonderSwanColor
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (expected,)
    rom = expected(path)
    assert rom.headers[_HEADER_NAME]['Color Support'].value is bool(flag)
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


@pytest.mark.parametrize('flag, mono, color', (
    (0x00, FormatMatch.STRUCTURE_MATCH, FormatMatch.BAD_STRUCTURE),
    (0x01, FormatMatch.BAD_STRUCTURE, FormatMatch.STRUCTURE_MATCH),
    (0xfe, FormatMatch.STRUCTURE_MATCH, FormatMatch.BAD_STRUCTURE),
    (0xff, FormatMatch.BAD_STRUCTURE, FormatMatch.STRUCTURE_MATCH),
))
def test_detection_by_color_flag(flag: int, mono: FormatMatch, color: FormatMatch, tmp_path: Path) -> None:
    '''A file with neither extension MUST be for the console that the lowest bit of its color byte indicates.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(_build_rom(color=flag))
    assert WonderSwan.file_match(path) == mono
    assert WonderSwanColor.file_match(path) == color


@pytest.mark.parametrize('ext, fmt', (('.ws', WonderSwan), ('.wsc', WonderSwanColor)))
@pytest.mark.parametrize('kwargs', (
    {'opcode': 0xe9},  # near jump instead of a far jump
    {'opcode': 0x00},
    {'maintenance': 0x01},  # bits that the console requires to be zero
    {'maintenance': 0x88},
    {'mapper': 0x10},
    {'mapper': 0x81},
))
def test_bad_header(ext: str, fmt: type[FlatROM], kwargs: dict[str, int], tmp_path: Path) -> None:
    '''Files without the far jump, or with bits set that the console prohibits, MUST NOT match.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(**kwargs))
    assert fmt.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('kwargs', (
    {'maintenance': 0x80},  # color splash bypass
    {'maintenance': 0xf0},
    {'mapper': 0x01},
))
def test_permitted_bits(kwargs: dict[str, int], tmp_path: Path) -> None:
    '''Bits of the maintenance and mapper bytes that the console permits MUST NOT prevent a match.'''
    path = tmp_path / 'game.ws'
    path.write_bytes(_build_rom(**kwargs))
    assert WonderSwan.file_match(path) == FormatMatch.FULL_MATCH


@pytest.mark.parametrize('kwargs, entry', (
    ({'checksum': 0x0000}, 'Checksum'),
    ({'save_type': 0x06}, 'Save Type'),
    ({'mapper': 0x02}, 'Mapper'),
))
def test_partial_match(kwargs: dict[str, int], entry: str, tmp_path: Path) -> None:
    '''A wrong checksum or an unknown save type or mapper MUST only be a partial match.'''
    path = tmp_path / 'game.wsc'
    path.write_bytes(_build_rom(**kwargs))
    assert WonderSwanColor.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert WonderSwanColor(path).headers[_HEADER_NAME][entry].valid is False


def test_checksum_byte_order(tmp_path: Path) -> None:
    '''A checksum stored in big-endian order MUST NOT validate.'''
    data = bytearray(_build_rom())
    data[-2:] = data[-2:][::-1]
    assert data[-2] != data[-1]
    path = tmp_path / 'game.ws'
    path.write_bytes(data)
    assert WonderSwan.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH


@pytest.mark.parametrize('size, code, expected', (
    (0x2_0000, 0x00, FormatMatch.FULL_MATCH),  # exactly the claimed size
    (0x4_0000, 0x00, FormatMatch.FULL_MATCH),  # larger than claimed
    (0x2_0000, 0x01, FormatMatch.SIZE_MISMATCH),  # smaller than claimed
    (0x2_0000, 0x0c, FormatMatch.FULL_MATCH),  # unknown value, which cannot be validated
))
def test_rom_size_validation(size: int, code: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''Only a file that is smaller than its header claims MUST be a size mismatch.'''
    path = tmp_path / 'game.ws'
    path.write_bytes(_build_rom(size=size, rom_size=code))
    assert WonderSwan.file_match(path) == expected


@pytest.mark.parametrize('fmt', (WonderSwan, WonderSwanColor))
@pytest.mark.parametrize('size, expected', (
    (0x10, False),
    (0xffff, False),
    (0x1_0000, True),
    (0x1_8000, False),
    (0x30_0000, True),
    (0x400_0000, True),
    (0x401_0000, False),
))
def test_size_limits(fmt: type[FlatROM], size: int, expected: bool) -> None:
    '''ROMs MUST be a whole number of 64 KiB banks of at most 64 MiB.'''
    assert (size in fmt.META.file_size) is expected


def test_detection_can_ignore_opposite_console_extension(tmp_path: Path) -> None:
    path = tmp_path / 'game.ws'
    path.write_bytes(_build_rom(color=1))
    assert WonderSwanColor.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    assert WonderSwan.file_match(path, ignore_extensions=True) is FormatMatch.BAD_STRUCTURE
