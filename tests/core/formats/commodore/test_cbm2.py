# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Commodore CBM-II cartridge formats.

   Synthetic CRT images follow the CRT chapter of the VICE file formats
   specification, which allows generic cartridges to fill a 4 KiB block at
   $1000 and 8 KiB blocks at $2000, $4000, and $6000.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats._platform import Platform
from frit.core.types.format import FormatMatch
from tests.core.formats.commodore.helpers import chip, crt, rom_data
from tests.upstream_ids import check_ids
lazy from frit.core.formats.commodore.cbm2 import CBM2CRT

if TYPE_CHECKING:
    from pathlib import Path

_CBM2: bytes = b'CBM2 CARTRIDGE  '


@pytest.mark.parametrize('chips', (
    (chip(rom_data(0x1000), address=0x1000),),
    (chip(rom_data(0x2000), address=0x6000),),
    (
        chip(rom_data(0x1000), address=0x1000),
        chip(rom_data(0x2000), address=0x2000),
        chip(rom_data(0x2000)[::-1], address=0x4000),
        chip(rom_data(0x2000), address=0x6000),
    ),
))
def test_crt_generic(chips: tuple[bytes, ...], tmp_path: Path) -> None:
    '''Generic CBM-II CRT images MUST match fully and expose their header and CHIP packets.'''
    data = crt(_CBM2, chips, version=0x0200, name=b'CBM2 Cart')
    path = tmp_path / 'cart.crt'
    path.write_bytes(data)

    assert CBM2CRT.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(CBM2CRT, FormatMatch.FULL_MATCH)]

    rom = CBM2CRT(path)
    header = rom.headers['CRT Header']
    assert header['Cartridge Name'].value == 'CBM2 Cart'
    assert header['Hardware Type'].value == 'Generic cartridge'
    assert rom.META.platform == Platform.COMMODORE_CBM2
    assert len(rom.chips) == len(chips)
    check_ids(rom, data)
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'


@pytest.mark.parametrize('signature, hardware_type, expected', (
    (_CBM2, 1, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'C128 CARTRIDGE  ', 0, FormatMatch.BAD_STRUCTURE),
))
def test_crt_rejected(signature: bytes, hardware_type: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''Unknown CBM-II hardware types and CRT images for other machines MUST NOT match.'''
    path = tmp_path / 'bad.crt'
    path.write_bytes(crt(signature, (chip(rom_data(0x2000), address=0x6000),), hardware_type=hardware_type, version=0x0200))
    assert CBM2CRT.file_match(path) == expected
