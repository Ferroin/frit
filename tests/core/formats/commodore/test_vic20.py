# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Commodore VIC-20 cartridge formats.

   Synthetic CRT images follow the CRT chapter of the VICE file formats
   specification, whose generic cartridges place each block at its load
   address in the expansion areas; the $A000 block carries the `A0CBM`
   autostart signature at offset 0x04.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats._platform import Platform
from frit.core.types.format import FormatMatch
from tests.core.formats.commodore.helpers import chip, crt, rom_data
from tests.upstream_ids import check_ids
lazy from frit.core.formats.commodore.vic20 import VIC20CRT

if TYPE_CHECKING:
    from pathlib import Path

_VIC20: bytes = b'VIC20 CARTRIDGE '
_A0CBM: bytes = b'\x09\xa0\x00\xa0A0\xc3\xc2\xcd'


@pytest.mark.parametrize('chips', (
    (chip(rom_data(0x2000, signature=_A0CBM), address=0xa000),),
    (chip(rom_data(0x2000), address=0x6000), chip(rom_data(0x2000, signature=_A0CBM), address=0xa000)),
    (chip(rom_data(0xc00), address=0x0400),),
))
def test_crt_generic(chips: tuple[bytes, ...], tmp_path: Path) -> None:
    '''Generic VIC-20 CRT images MUST match fully and expose their header and CHIP packets.'''
    data = crt(_VIC20, chips, version=0x0200, name=b'VIC20 GAME')
    path = tmp_path / 'game.crt'
    path.write_bytes(data)

    assert VIC20CRT.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(VIC20CRT, FormatMatch.FULL_MATCH)]

    rom = VIC20CRT(path)
    header = rom.headers['CRT Header']
    assert header['Cartridge Name'].value == 'VIC20 GAME'
    assert header['Hardware Type'].value == 'Generic cartridge'
    assert rom.META.platform == Platform.COMMODORE_VIC20
    assert len(rom.chips) == len(chips)
    check_ids(rom, data)
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'


@pytest.mark.parametrize('hardware_type, name', ((1, 'Mega-Cart'), (9, 'Write Now')))
def test_crt_hardware_types(hardware_type: int, name: str, tmp_path: Path) -> None:
    '''VIC-20 hardware types MUST be reported by name.'''
    path = tmp_path / 'cart.crt'
    path.write_bytes(crt(_VIC20, (chip(rom_data(0x2000), address=0xa000),), hardware_type=hardware_type, version=0x0200))
    assert VIC20CRT(path).headers['CRT Header']['Hardware Type'].value == name


@pytest.mark.parametrize('signature, hardware_type, expected', (
    (_VIC20, 10, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'PLUS4 CARTRIDGE ', 0, FormatMatch.BAD_STRUCTURE),
))
def test_crt_rejected(signature: bytes, hardware_type: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''Unknown VIC-20 hardware types and CRT images for other machines MUST NOT match.'''
    path = tmp_path / 'bad.crt'
    path.write_bytes(crt(signature, (chip(rom_data(0x2000), address=0xa000),), hardware_type=hardware_type, version=0x0200))
    assert VIC20CRT.file_match(path) == expected
