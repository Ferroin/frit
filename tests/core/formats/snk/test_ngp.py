# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Neo Geo Pocket and Neo Geo Pocket Color cartridges start with a 64 byte header.

   Layout of the header (the RomHeader structure), with the license text at 0x00, the entry point at 0x1C, the
   catalog number at 0x20, the catalog sub-number at 0x22, the system at 0x23, the game title at 0x24, and
   reserved bytes from 0x30, as defined by NeoPop:
   https://github.com/libretro/beetle-ngp-libretro/blob/master/mednafen/ngp/rom.h

   The mapping of the ROM at 0x200000, the value 0x10 of the system byte for the Neo Geo Pocket Color, and the
   notation of catalog numbers as four hexadecimal digits:
   http://devrs.com/ngp/files/ngpctech.txt

   The two license texts are those found in commercial cartridges. The choice between the two consoles for
   files with neither of their extensions and the bounds of a valid entry point are not documented properties
   of the format, so their tests are based on the implementation.

   RetroAchievements identifies cartridges by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.snk',
    'frit.core.registry',
    'frit.core.types.format',
    'io',
    'pytest',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.snk import NeoGeoPocket, NeoGeoPocketColor, NeoGeoPocketHeader
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.core.rom.flat import FlatROM

_HEADER_NAME: Final = NeoGeoPocketHeader.META.name
_LICENSED: Final = b' LICENSED BY SNK CORPORATION'
_COPYRIGHT: Final = b'COPYRIGHT BY SNK CORPORATION'


def _build_rom(
    *,
    size: int = 0x8_0000,
    license_text: bytes = _LICENSED,
    entry: int = 0x20_0040,
    catalog: int = 0x0123,
    sub_catalog: int = 0x04,
    system: int = 0x00,
    title: bytes = b'FRIT TEST   ',
) -> bytes:
    '''Build a synthetic ROM that starts with the RomHeader structure.'''
    data = bytearray(index * 29 % 251 for index in range(size))
    header = bytearray(0x40)
    header[0x00:0x1c] = license_text
    header[0x1c:0x20] = entry.to_bytes(4, 'little')
    header[0x20:0x22] = catalog.to_bytes(2, 'little')
    header[0x22] = sub_catalog
    header[0x23] = system
    header[0x24:0x30] = title
    assert len(header) == 0x40
    data[:0x40] = header

    return bytes(data)


def test_header_fields() -> None:
    '''Every field MUST be read from its offset in the RomHeader structure.'''
    header = NeoGeoPocketHeader(BytesIO(_build_rom(system=0x10)))
    assert header.offset == 0
    assert len(header.raw) == 0x40
    assert header['License'].value == 'LICENSED BY SNK CORPORATION'
    assert header['Entry Point'].value == 0x20_0040
    assert header['Entry Point'].valid is True
    assert header['Catalog Number'].value == '0123'
    assert header['Catalog Sub-Number'].value == 0x04
    assert header['System'].value == 'Neo Geo Pocket Color'
    assert header['System'].valid is True
    assert header['Game Title'].value == 'FRIT TEST'
    assert header.fields['Reserved'] == b'\0' * 16


@pytest.mark.parametrize('license_text, expected', (
    (_LICENSED, 'LICENSED BY SNK CORPORATION'),
    (_COPYRIGHT, 'COPYRIGHT BY SNK CORPORATION'),
))
def test_license(license_text: bytes, expected: str, tmp_path: Path) -> None:
    '''Both license texts MUST be recognized.'''
    path = tmp_path / 'game.ngp'
    path.write_bytes(_build_rom(license_text=license_text))
    assert NeoGeoPocket.file_match(path) == FormatMatch.FULL_MATCH
    assert NeoGeoPocket(path).headers[_HEADER_NAME]['License'].value == expected


@pytest.mark.parametrize('license_text', (
    b'COPYRIGHT BY SNK corporation',
    b'LICENSED BY SNK CORPORATION ',
    b'  LICENSED BY SNK CORPORATIO',
    b'\0' * 28,
    b'\xff' * 28,
))
@pytest.mark.parametrize('ext, fmt', (('.ngp', NeoGeoPocket), ('.ngc', NeoGeoPocketColor)))
def test_bad_license(license_text: bytes, ext: str, fmt: type[FlatROM], tmp_path: Path) -> None:
    '''Files without one of the license texts at their start MUST NOT match.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(license_text=license_text))
    assert fmt.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('title, expected', (
    (b'TWELVE CHARS', 'TWELVE CHARS'),
    (b'PADDED\0\0\0\0\0\0', 'PADDED'),
    (b'            ', ''),
    (b'CAF\xe9        ', "Unknown (b'CAF\\xe9        ')"),
))
def test_title(title: bytes, expected: str) -> None:
    '''Titles MUST be decoded as ASCII without their padding of spaces or zero bytes.'''
    assert NeoGeoPocketHeader(BytesIO(_build_rom(title=title)))['Game Title'].value == expected


@pytest.mark.parametrize('ext, mono, color', (
    ('.ngp', FormatMatch.FULL_MATCH, FormatMatch.NO_MATCH),
    ('.ngc', FormatMatch.NO_MATCH, FormatMatch.FULL_MATCH),
))
@pytest.mark.parametrize('system', (0x00, 0x10))
def test_detection_by_extension(ext: str, mono: FormatMatch, color: FormatMatch, system: int, tmp_path: Path) -> None:
    '''Files with the extension of either console MUST match that console, whatever their header indicates.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(system=system))
    assert NeoGeoPocket.file_match(path) == mono
    assert NeoGeoPocketColor.file_match(path) == color
    fmt = NeoGeoPocket if mono == FormatMatch.FULL_MATCH else NeoGeoPocketColor
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (fmt,)
    rom = fmt(path)
    assert rom.headers[_HEADER_NAME]['Catalog Number'].value == '0123'
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.parametrize('system, mono, color', (
    (0x00, FormatMatch.STRUCTURE_MATCH, FormatMatch.BAD_STRUCTURE),
    (0x10, FormatMatch.BAD_STRUCTURE, FormatMatch.STRUCTURE_MATCH),
))
def test_detection_by_system(system: int, mono: FormatMatch, color: FormatMatch, tmp_path: Path) -> None:
    '''Files with neither extension MUST match the console that their header indicates.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(_build_rom(system=system))
    assert NeoGeoPocket.file_match(path) == mono
    assert NeoGeoPocketColor.file_match(path) == color


@pytest.mark.parametrize('ext, fmt, expected', (
    ('.ngp', NeoGeoPocket, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    ('.ngc', NeoGeoPocketColor, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    ('.rom', NeoGeoPocket, FormatMatch.BAD_STRUCTURE),
    ('.rom', NeoGeoPocketColor, FormatMatch.BAD_STRUCTURE),
))
@pytest.mark.parametrize('system', (0x01, 0x20, 0xff))
def test_unknown_system(ext: str, fmt: type[FlatROM], expected: FormatMatch, system: int, tmp_path: Path) -> None:
    '''An unknown system MUST only be a partial match by extension, and no match for either console without one.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(system=system))
    assert fmt.file_match(path) == expected

    if expected == FormatMatch.PARTIAL_STRUCTURE_MATCH:
        data = fmt(path).headers[_HEADER_NAME]['System']
        assert data.value == f'Unknown ({system:#04x})'
        assert data.valid is False


@pytest.mark.parametrize('size, entry, valid', (
    (0x8_0000, 0x20_0040, True),  # first byte after the header
    (0x8_0000, 0x27_ffff, True),  # last byte of the ROM
    (0x8_0000, 0x28_0000, False),  # first byte after the ROM
    (0x8_0000, 0x20_003f, False),  # inside the header
    (0x8_0000, 0x20_0000, False),
    (0x8_0000, 0x00_0040, False),  # offset instead of an address
    (0x8_0000, 0xff_0000, False),  # in the BIOS
    (0x40_0000, 0x3f_ffff, True),  # last byte that is mapped at the base address
    (0x40_0000, 0x40_0000, False),  # not mapped at the base address
))
def test_entry_point(size: int, entry: int, valid: bool, tmp_path: Path) -> None:
    '''An entry point outside of the mapped ROM that follows the header MUST only be a partial match.'''
    path = tmp_path / 'game.ngp'
    path.write_bytes(_build_rom(size=size, entry=entry))
    assert NeoGeoPocket.file_match(path) == (FormatMatch.FULL_MATCH if valid else FormatMatch.PARTIAL_STRUCTURE_MATCH)
    data = NeoGeoPocket(path).headers[_HEADER_NAME]['Entry Point']
    assert data.value == entry
    assert data.valid is valid


@pytest.mark.parametrize('fmt', (NeoGeoPocket, NeoGeoPocketColor))
@pytest.mark.parametrize('size, expected', (
    (0x40, False),
    (0x41, True),
    (0x8_0000, True),
    (0x40_0000, True),
    (0x40_0001, False),
))
def test_size_limits(fmt: type[FlatROM], size: int, expected: bool) -> None:
    '''ROMs MUST hold more than the header, and MUST be no more than 4 MiB in size.'''
    assert (size in fmt.META.file_size) is expected
