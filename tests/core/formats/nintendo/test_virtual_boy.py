# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Virtual Boy ROMs hold a 32 byte header directly below the exception handlers that end the ROM.

   Location of the header at 0xFFFFFDE0-0xFFFFFDFF, which is 0x220 bytes before the end of the ROM, its layout
   (title, reserved bytes, maker code, game code, and version), the major version always being 1, and the
   mirroring of the ROM in its 16 MiB address range:
   http://perfectkiosk.net/stsvb.html

   The printable characters required of the maker and game codes are not specified beyond being ASCII, so the
   tests of characters outside of that range are based on the implementation.

   RetroAchievements identifies ROMs by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.nintendo',
    'frit.core.registry',
    'frit.core.types.format',
    'io',
    'pytest',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.nintendo import VirtualBoy, VirtualBoyHeader
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_HEADER_NAME: Final = VirtualBoyHeader.META.name


def _build_rom(
    *,
    size: int = 0x8_0000,
    title: bytes = b'FRIT TEST',
    reserved: bytes = b'\0' * 5,
    maker: bytes = b'FR',
    code: bytes = b'VFTE',
    version: int = 0,
) -> bytes:
    '''Build a synthetic ROM with a header 0x220 bytes before its end, followed by the exception handlers.'''
    data = bytearray(index * 31 % 251 for index in range(size))
    header = title.ljust(20, b' ') + reserved + maker + code + bytes((version,))
    assert len(header) == 0x20
    data[-0x220:-0x200] = header
    data[-0x200:] = b'\xff' * 0x200

    return bytes(data)


def test_header_fields() -> None:
    '''Every field MUST be read from its documented offset.'''
    data = _build_rom(version=3)
    header = VirtualBoyHeader(BytesIO(data))
    assert header.offset == len(data) - 0x220
    assert len(header.raw) == 0x20
    assert header.fields['Game Title'] == b'FRIT TEST           '
    assert header['Game Title'].value == 'FRIT TEST'
    assert header['Reserved'].value == b'\0' * 5
    assert header['Maker Code'].value == 'FR'
    assert header['Game Code'].value == 'VFTE'
    assert header['Version'].value == '1.3'
    assert header['ROM Size'].value == len(data)
    assert header['ROM Size'].valid is True


@pytest.mark.parametrize('raw, expected', (
    (b'VB \xdc\xd8\xb5\xd7\xdd\xc4\xde', 'VB ﾜﾘｵﾗﾝﾄﾞ'),  # half-width katakana
    (b'\x83\x65\x83\x58\x83\x67', 'テスト'),  # double-byte characters
    (b'TWENTY CHARACTERS...', 'TWENTY CHARACTERS...'),
    (b'', ''),
    (b'\x83', "Unknown (b'\\x83                   ')"),  # truncated double-byte character
))
def test_title(raw: bytes, expected: str) -> None:
    '''Titles MUST be decoded as Shift JIS without their padding.'''
    assert VirtualBoyHeader(BytesIO(_build_rom(title=raw)))['Game Title'].value == expected


@pytest.mark.parametrize('ext, expected', (('.vb', FormatMatch.FULL_MATCH), ('.rom', FormatMatch.STRUCTURE_MATCH)))
@pytest.mark.parametrize('size', (0x400, 0x8_0000, 0x10_0000, 0x20_0000))
def test_detection(ext: str, expected: FormatMatch, size: int, tmp_path: Path) -> None:
    '''ROMs MUST be detected by their header, wherever the size of the ROM places it.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(size=size))
    assert VirtualBoy.file_match(path) == expected
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (VirtualBoy,)
    rom = VirtualBoy(path)
    assert rom.headers[_HEADER_NAME]['Game Code'].value == 'VFTE'
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.parametrize('reserved', (b'\0\0\0\0\x01', b'\x01\0\0\0\0', b'     ', b'\xff' * 5))
def test_bad_reserved(reserved: bytes, tmp_path: Path) -> None:
    '''Headers whose reserved bytes are not zero MUST NOT match.'''
    path = tmp_path / 'game.vb'
    path.write_bytes(_build_rom(reserved=reserved))
    assert VirtualBoy.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('maker, code', (
    (b'\0\0', b'VFTE'),
    (b'F\xff', b'VFTE'),
    (b'FR', b'\0\0\0\0'),
    (b'FR', b'VFT\x7f'),
    (b'FR', b'VFT\x1f'),
))
def test_bad_codes(maker: bytes, code: bytes, tmp_path: Path) -> None:
    '''Headers whose maker or game code is not printable ASCII MUST NOT match.'''
    path = tmp_path / 'game.vb'
    path.write_bytes(_build_rom(maker=maker, code=code))
    assert VirtualBoy.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_header_not_at_start(tmp_path: Path) -> None:
    '''A header that is not 0x220 bytes before the end of the file MUST NOT match.'''
    path = tmp_path / 'game.vb'
    path.write_bytes(_build_rom() + b'\xff' * 0x10)
    assert VirtualBoy.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('size', (0x600, 0x8_0200, 0xc_0000))
def test_size_mismatch(size: int, tmp_path: Path) -> None:
    '''ROMs that are not a power of two in size MUST only be a size mismatch, as they cannot be mirrored.'''
    path = tmp_path / 'game.vb'
    path.write_bytes(_build_rom(size=size))
    assert VirtualBoy.file_match(path) == FormatMatch.SIZE_MISMATCH
    data = VirtualBoy(path).headers[_HEADER_NAME]['ROM Size']
    assert data.value == size
    assert data.valid is False


@pytest.mark.parametrize('size, expected', (
    (0x21f, False),
    (0x220, True),
    (0x10_0000, True),
    (0x100_0000, True),
    (0x100_0001, False),
))
def test_size_limits(size: int, expected: bool) -> None:
    '''ROMs MUST hold the header and the exception handlers, and MUST fit the 16 MiB address range of the game pak.'''
    assert (size in VirtualBoy.META.file_size) is expected
