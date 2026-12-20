# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Commodore 64 cartridge formats.

   Synthetic CRT images follow the CRT chapter of the VICE file formats
   specification, including its sample headers for generic 8 KiB, 16 KiB, and
   Ultimax cartridges.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats._platform import Platform
from frit.core.types.format import FormatMatch
from tests.core.formats.commodore.helpers import chip, crt, rom_data
from tests.upstream_ids import check_ids
lazy from frit.core.formats.commodore.c64 import C64CRT

if TYPE_CHECKING:
    from pathlib import Path

_C64: bytes = b'C64 CARTRIDGE   '


@pytest.mark.parametrize('chips, exrom, game, mode', (
    ((chip(rom_data(0x2000)),), 0, 1, '8K game'),
    ((chip(rom_data(0x4000)),), 0, 0, '16K game'),
    ((chip(rom_data(0x1000), address=0xf000),), 1, 0, 'Ultimax'),
    ((chip(rom_data(0x2000)), chip(rom_data(0x2000), address=0xa000)), 0, 0, '16K game'),
))
def test_crt_generic(chips: tuple[bytes, ...], exrom: int, game: int, mode: str, tmp_path: Path) -> None:
    '''Generic C64 CRT images MUST match fully and expose their header and CHIP packets.'''
    data = crt(_C64, chips, exrom=exrom, game=game, name=b'ATTACK OF THE MUTANT CAMELS')
    path = tmp_path / 'game.crt'
    path.write_bytes(data)

    assert C64CRT.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(C64CRT, FormatMatch.FULL_MATCH)]

    rom = C64CRT(path)
    header = rom.headers['CRT Header']
    assert header['Cartridge Name'].value == 'ATTACK OF THE MUTANT CAMELS'
    assert header['Hardware Type'].value == 'Generic cartridge'
    assert header['Startup Mode'].value == mode
    assert header['Version'].value == 0x0100
    assert rom.headers_ok
    assert rom.META.platform == Platform.COMMODORE_64
    assert len(rom.chips) == len(chips)
    assert rom.chips[0].info['chip_type'] == 'ROM'
    assert rom.chips[-1].info['load_address'] == (0xa000 if len(chips) == 2 else rom.chips[0].load_address)
    assert rom.info['chips'] == tuple(c.info for c in rom.chips)
    check_ids(rom, data, ra_data=data)


def test_crt_banked(tmp_path: Path) -> None:
    '''Banked C64 CRT images MUST list each CHIP packet with its bank and chip type.'''
    chips = tuple(chip(rom_data(0x2000), bank=bank, chip_type=2) for bank in range(4))
    path = tmp_path / 'easyflash.crt'
    path.write_bytes(crt(_C64, chips, hardware_type=32, exrom=1, game=0, version=0x0101))

    rom = C64CRT(path)
    assert rom.headers['CRT Header']['Hardware Type'].value == 'EasyFlash'
    assert [c.info['bank'] for c in rom.chips] == [0, 1, 2, 3]
    assert {c.info['chip_type'] for c in rom.chips} == {'Flash ROM'}
    assert C64CRT.file_match(path) == FormatMatch.FULL_MATCH


def test_crt_short_header_length(tmp_path: Path) -> None:
    '''Images recording the incorrect header length 0x20 MUST still be read with CHIP packets at 0x40.'''
    path = tmp_path / 'short.crt'
    path.write_bytes(crt(_C64, (chip(rom_data(0x2000)),), header_length=0x20))
    assert C64CRT.file_match(path) == FormatMatch.FULL_MATCH
    assert C64CRT(path).chips[0].offset == 0x50


def test_crt_unknown_chip_type(tmp_path: Path) -> None:
    '''Unknown chip types MUST be reported without rejecting the image.'''
    path = tmp_path / 'odd.crt'
    path.write_bytes(crt(_C64, (chip(rom_data(0x2000), chip_type=9),)))
    assert C64CRT(path).chips[0].info['chip_type'] == 'Unknown (9)'


@pytest.mark.parametrize('data, expected', (
    (crt(_C64, (chip(rom_data(0x2000)),), hardware_type=999), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (crt(_C64, (chip(rom_data(0x2000)),), version=0x0300), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (crt(_C64, (chip(rom_data(0x2000)),), header_length=0x30), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (crt(_C64, (chip(rom_data(0x2000)),), header_length=0x10_0000), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (crt(_C64, ()), FormatMatch.INVALID),
    (crt(_C64, (bytes(0x10),), header_length=0x50), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (crt(_C64, (chip(rom_data(0x2000))[:-1],)), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (crt(_C64, (chip(rom_data(0x2000), length=0x100),)), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (crt(_C64, (b'CHIQ' + chip(rom_data(0x2000))[4:],)), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (crt(_C64, (chip(rom_data(0x2000)),))[:-0x2000] + b'CHI', FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (crt(b'C65 CARTRIDGE   ', (chip(rom_data(0x2000)),)), FormatMatch.BAD_STRUCTURE),
))
def test_crt_rejected(data: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''CRT images with invalid headers or CHIP packet framing MUST NOT match.'''
    path = tmp_path / 'bad.crt'
    path.write_bytes(data)
    assert C64CRT.file_match(path) == expected


def test_crt_other_machine_signature(tmp_path: Path) -> None:
    '''CRT images for other machines MUST NOT match the C64 format.'''
    path = tmp_path / 'vic.crt'
    path.write_bytes(crt(b'VIC20 CARTRIDGE ', (chip(rom_data(0x2000), address=0xa000),)))
    assert C64CRT.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_crt_invalid_header_length_load(tmp_path: Path) -> None:
    '''Loading a CRT image whose header length overlaps the name MUST fail.'''
    path = tmp_path / 'bad.crt'
    path.write_bytes(crt(_C64, (chip(rom_data(0x2000)),), header_length=0x30))
    with pytest.raises(ValueError, match='header length'):
        C64CRT(path)
