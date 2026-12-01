# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.nintendo.gba'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import zlib

lazy from io import BytesIO

import pytest

lazy from frit.core.formats.nintendo import gba
lazy from frit.core.formats.nintendo.gba import GameBoyAdvance
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from tests.core.formats.conftest import HeaderFactory

GBA_ROMS: Final = (
    '240pee_mb.gba',
    'gba-dvd.gba',
)


@pytest.mark.romtest
@pytest.mark.parametrize('n', GBA_ROMS)
def test_GameBoyAdvance_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoyAdvance.file_match() identifies valid ROMs.'''
    assert GameBoyAdvance.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', GBA_ROMS)
def test_GameBoyAdvance_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoyAdvance ROM instances works and that their IDs match rcheevos and RetroArch.'''
    path = get_test_data(n)
    rom = GameBoyAdvance(path)
    data = path.read_bytes()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'


# Game-code fields and checksum: GBATEK, GBA Cartridge Header.
# https://problemkaputt.de/gbatek.htm#gbacartridgeheader
@pytest.mark.parametrize('code, expected', (
    (b'PASS', 'Nintendo DS PASSme Image'),
    (b'AXXE', 'Normal cartridge (Rev A)'),
    (b'BXXE', 'Normal cartridge (Rev B)'),
    (b'FXXE', 'Famicom/Classic NES Series cartridge'),
    (b'KXXE', 'Cartridge with Accelerometer'),
    (b'PXXE', 'e-Reader'),
    (b'RXXE', 'Cartridge with rumble and z-axis gyroscope'),
    (b'UXXE', 'Cartridge with RTC and solar sensor'),
    (b'VXXE', 'Cartridge with rumble'),
    (b'XXXX', 'Unknown'),
))
def test_cartridge_type_codes(code: bytes, expected: str, header_factory: HeaderFactory) -> None:
    '''Game-code prefixes MUST identify each documented cartridge type.'''
    assert gba._parse_gba_cart_type(header_factory(frozendict({'Game Code': code}))) == expected


@pytest.mark.parametrize('code, expected', (
    (b'PASS', 'Any'),
    (b'AXXD', 'German'),
    (b'AXXE', 'USA/English'),
    (b'AXXF', 'French'),
    (b'AXXI', 'Italian'),
    (b'AXXJ', 'Japan'),
    (b'AXXP', 'Europe'),
    (b'AXXS', 'Spanish'),
    (b'AXXX', 'Unknown'),
))
def test_region_codes(code: bytes, expected: str, header_factory: HeaderFactory) -> None:
    '''Game-code suffixes MUST identify each supported region and unknown codes.'''
    assert gba._parse_gba_region(header_factory(frozendict({'Game Code': code}))) == expected


@pytest.mark.parametrize('valid', (False, True))
def test_checksum_validation(valid: bool, header_factory: HeaderFactory) -> None:
    '''The checksum MUST subtract bytes 0xa0 through 0xbc and the constant 0x19.'''
    raw = bytes(range(0xc0))
    expected = (-sum(range(0xa0, 0xbd)) - 0x19) & 0xff
    assert gba.gba_header_checksum(raw) == expected
    checksum = expected if valid else expected ^ 1
    result, message = gba._gba_validate_header_checksum(checksum, header_factory(frozendict(), raw=raw), BytesIO())
    assert result is valid
    assert bool(message) is not valid
