# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Uzebox ROMs in UZE format are a program preceded by a 512 byte header.

   Layout of the header (the RomHeader structure), the marker, and the computation of the program size and of
   the CRC32 over the program alone:
   https://github.com/Uzebox/uzebox/blob/master/tools/packrom/packrom.cpp

   RetroAchievements identifies ROMs by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.uzebox',
    'frit.core.registry',
    'frit.core.types.format',
    'io',
    'pytest',
    'typing',
    'zlib',
)

import zlib

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.uzebox import Uzebox, UzeboxHeader
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_HEADER_SIZE: Final = 0x200
_HEADER_NAME: Final = UzeboxHeader.META.name
_PROGRAM: Final = bytes(index * 7 % 251 for index in range(0x1000))


def _build_rom(
    *,
    marker: bytes = b'UZEBOX',
    version: int = 1,
    target: int = 0,
    program: bytes = _PROGRAM,
    program_size: int | None = None,
    year: int = 2026,
    name: bytes = b'FRIT Test',
    author: bytes = b'FRIT Authors',
    crc: int | None = None,
    description: bytes = b'A synthetic program',
    dependency: bytes = b'',
) -> bytes:
    '''Build a synthetic ROM from the RomHeader structure, with correct size and CRC32 fields unless given.'''
    header = bytearray(_HEADER_SIZE)
    header[0x000:0x006] = marker
    header[0x006] = version
    header[0x007] = target
    header[0x008:0x00c] = (len(program) if program_size is None else program_size).to_bytes(4, 'little')
    header[0x00c:0x00e] = year.to_bytes(2, 'little')
    header[0x00e:0x00e + len(name)] = name
    header[0x02e:0x02e + len(author)] = author
    header[0x04e:0x14e] = bytes(range(0x100))
    header[0x14e:0x152] = (zlib.crc32(program) if crc is None else crc).to_bytes(4, 'little')
    header[0x152] = 0x01
    header[0x153:0x153 + len(description)] = description
    header[0x195:0x199] = len(dependency).to_bytes(4, 'little')

    return bytes(header) + program + dependency


def test_header_fields() -> None:
    '''Every field MUST be read from its offset in the RomHeader structure.'''
    header = UzeboxHeader(BytesIO(_build_rom(target=1, dependency=b'data' * 4)))
    assert len(header.raw) == _HEADER_SIZE
    assert header['Header Version'].value == 1
    assert header['Target'].value == 'ATmega1284'
    assert header['Program Size'].value == len(_PROGRAM)
    assert header['Program Size'].valid is True
    assert header['Year'].value == 2026
    assert header['Name'].value == 'FRIT Test'
    assert header['Author'].value == 'FRIT Authors'
    assert header['Description'].value == 'A synthetic program'
    assert header['CRC32'].value == zlib.crc32(_PROGRAM)
    assert header['CRC32'].valid is True
    assert header['Dependency Size'].value == 16
    assert header.fields['Icon'] == bytes(range(0x100))
    assert header.fields['Supported Peripherals'] == 0x01


@pytest.mark.parametrize('raw, expected', (
    (b'Name\0junk after the terminator', 'Name'),
    (b'N' * 32, 'N' * 32),
    (b'', ''),
    (b'  padded  ', 'padded'),
    (b'Caf\xe9', 'Caf�'),
))
def test_text_fields(raw: bytes, expected: str) -> None:
    '''Text fields MUST end at their first zero byte, or fill their field without one.'''
    assert UzeboxHeader(BytesIO(_build_rom(name=raw)))['Name'].value == expected


@pytest.mark.parametrize('ext, expected', (('.uze', FormatMatch.FULL_MATCH), ('.bin', FormatMatch.STRUCTURE_MATCH)))
@pytest.mark.parametrize('dependency', (b'', b'dependency data'))
def test_detection(ext: str, expected: FormatMatch, dependency: bytes, tmp_path: Path) -> None:
    '''ROMs MUST be detected by their header, with or without data following the program.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(dependency=dependency))
    assert Uzebox.file_match(path) == expected
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (Uzebox,)
    rom = Uzebox(path)
    assert rom.headers[_HEADER_NAME]['Name'].value == 'FRIT Test'
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.parametrize('marker', (b'uzebox', b'UZEBOY', b'\0' * 6))
def test_bad_marker(marker: bytes, tmp_path: Path) -> None:
    '''Files without the marker MUST NOT match.'''
    path = tmp_path / 'game.uze'
    path.write_bytes(_build_rom(marker=marker))
    assert Uzebox.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('version', (0, 1, 2))
def test_header_version(version: int, tmp_path: Path) -> None:
    '''The header version MUST NOT affect detection, as packrom does not check it.'''
    path = tmp_path / 'game.uze'
    path.write_bytes(_build_rom(version=version))
    assert Uzebox.file_match(path) == FormatMatch.FULL_MATCH
    assert Uzebox(path).headers[_HEADER_NAME]['Header Version'].value == version


@pytest.mark.parametrize('crc, target, entry, value', (
    (0x1234_5678, 0, 'CRC32', 0x1234_5678),
    (None, 2, 'Target', 'Unknown (0x02)'),
))
def test_partial_match(crc: int | None, target: int, entry: str, value: int | str, tmp_path: Path) -> None:
    '''A wrong CRC32 or an unknown target MUST only be a partial match.'''
    path = tmp_path / 'game.uze'
    path.write_bytes(_build_rom(crc=crc, target=target))
    assert Uzebox.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    data = Uzebox(path).headers[_HEADER_NAME][entry]
    assert data.value == value
    assert data.valid is False


def test_crc_excludes_dependency_data(tmp_path: Path) -> None:
    '''The CRC32 MUST cover the program only, and not the data that follows it.'''
    path = tmp_path / 'game.uze'
    path.write_bytes(_build_rom(crc=zlib.crc32(_PROGRAM + b'dependency'), dependency=b'dependency'))
    assert Uzebox.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH


@pytest.mark.parametrize('program_size', (len(_PROGRAM) + 1, 0x1_0000))
def test_truncated_program(program_size: int, tmp_path: Path) -> None:
    '''A file that holds less than its program size MUST be a size mismatch.'''
    path = tmp_path / 'game.uze'
    path.write_bytes(_build_rom(program_size=program_size, crc=zlib.crc32(_PROGRAM)))
    assert Uzebox.file_match(path) == FormatMatch.SIZE_MISMATCH


def test_empty_program(tmp_path: Path) -> None:
    '''A program size of zero MUST be a size mismatch.'''
    path = tmp_path / 'game.uze'
    path.write_bytes(_build_rom(program_size=0, crc=0))
    assert Uzebox.file_match(path) == FormatMatch.SIZE_MISMATCH


@pytest.mark.parametrize('size, expected', ((0x200, False), (0x201, True), (0xf200, True), (0x10_0000, True)))
def test_size_limits(size: int, expected: bool) -> None:
    '''ROMs MUST hold a header and at least one byte of program.'''
    assert (size in Uzebox.META.file_size) is expected
