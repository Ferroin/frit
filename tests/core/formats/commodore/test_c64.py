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
lazy from frit.core.formats.commodore._crt import contiguous_chips
lazy from frit.core.formats.commodore.c64 import C64CRT, COMMODORE_64, C64Raw

if TYPE_CHECKING:
    from pathlib import Path

_C64: bytes = b'C64 CARTRIDGE   '
_CBM80: bytes = b'\x09\x80\x5e\xfe\xc3\xc2\xcd\x38\x30'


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


@pytest.mark.parametrize('size, name', ((0x2000, 'game.bin'), (0x4000, 'game.rom')))
def test_raw_valid(size: int, name: str, tmp_path: Path) -> None:
    '''Raw 8 KiB and 16 KiB C64 cartridge dumps with the CBM80 signature MUST match and expose their vectors.'''
    data = rom_data(size, signature=_CBM80)
    path = tmp_path / name
    path.write_bytes(data)

    assert C64Raw.file_match(path) == FormatMatch.FULL_MATCH
    assert COMMODORE_64.file_match(path) == FormatMatch.FULL_MATCH
    assert C64Raw.file_match(path, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH

    rom = C64Raw(path)
    header = rom.headers['Autostart Header']
    assert header['Cold Start Vector'].value == 0x8009
    assert header['Warm Start Vector'].value == 0xfe5e
    assert rom.media == 'Cartridge'
    check_ids(rom, data, ra_data=data)


@pytest.mark.parametrize('data, expected', (
    (rom_data(0x2000), FormatMatch.BAD_STRUCTURE),
    (rom_data(0x2000, signature=_CBM80[:4] + b'CBM80'), FormatMatch.BAD_STRUCTURE),
    (rom_data(0x3000, signature=_CBM80), FormatMatch.INVALID),
    (rom_data(0x6000, signature=_CBM80), FormatMatch.INVALID),
))
def test_raw_rejected(data: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''Raw dumps without the PETSCII CBM80 signature or of other sizes MUST NOT match.'''
    path = tmp_path / 'bad.bin'
    path.write_bytes(data)
    assert C64Raw.file_match(path) == expected


def test_crt_not_raw(tmp_path: Path) -> None:
    '''A CRT image MUST NOT be detected as a raw dump.'''
    path = tmp_path / 'game.crt'
    path.write_bytes(crt(_C64, (chip(rom_data(0x2000, signature=_CBM80)),)))
    assert C64Raw.file_match(path, ignore_extensions=True) <= FormatMatch.NO_MATCH


@pytest.mark.parametrize('size, game', ((0x2000, 1), (0x4000, 0)))
def test_convert_raw_to_crt(size: int, game: int, tmp_path: Path) -> None:
    '''Raw dumps MUST convert to generic CRT images in 8K or 16K game mode that convert back unchanged.'''
    data = rom_data(size, signature=_CBM80)
    source = tmp_path / 'game.bin'
    source.write_bytes(data)
    target = tmp_path / 'game.crt'

    assert C64CRT.convert(C64Raw(source), target) is None
    assert target.read_bytes() == crt(_C64, (chip(data),), exrom=0, game=game, name=b'')
    rom = C64CRT(target)
    assert rom.headers['CRT Header']['Startup Mode'].value == ('8K game' if game else '16K game')

    back = tmp_path / 'back.bin'
    C64Raw.convert(rom, back)
    assert back.read_bytes() == data


def test_convert_split_crt_to_raw(tmp_path: Path) -> None:
    '''CRT images holding ROML and ROMH as separate chips MUST convert to one raw dump.'''
    low = rom_data(0x2000, signature=_CBM80)
    high = rom_data(0x2000)[::-1]
    source = tmp_path / 'game.crt'
    source.write_bytes(crt(_C64, (chip(high, address=0xa000), chip(low)), game=0))
    target = tmp_path / 'game.bin'
    C64Raw.convert(C64CRT(source), target)
    assert target.read_bytes() == low + high


@pytest.mark.parametrize('chips, hardware_type, message', (
    ((chip(rom_data(0x2000, signature=_CBM80)),), 19, 'generic'),
    ((chip(rom_data(0x2000, signature=_CBM80), bank=1),), 0, 'contiguous'),
    ((chip(rom_data(0x2000, signature=_CBM80), address=0xa000),), 0, 'contiguous'),
    ((chip(rom_data(0x2000, signature=_CBM80)), chip(b'')), 0, 'contiguous'),
    ((chip(rom_data(0x1000, signature=_CBM80)),), 0, 'raw dump size'),
    ((chip(rom_data(0x2000)),), 0, 'CBM80'),
))
def test_convert_crt_to_raw_rejected(chips: tuple[bytes, ...], hardware_type: int, message: str, tmp_path: Path) -> None:
    '''CRT images that do not hold a standard cartridge MUST NOT convert to raw dumps.'''
    source = tmp_path / 'game.crt'
    source.write_bytes(crt(_C64, chips, hardware_type=hardware_type))
    target = tmp_path / 'game.bin'
    with pytest.raises(ValueError, match=message):
        C64Raw.convert(C64CRT(source), target)
    assert not target.exists()


def test_convert_requires_crt_source(tmp_path: Path) -> None:
    '''Extracting CHIP packets MUST reject ROMs that are not CRT images.'''
    source = tmp_path / 'game.bin'
    source.write_bytes(rom_data(0x2000, signature=_CBM80))
    with pytest.raises(ValueError, match='not a CRT'):
        contiguous_chips(C64Raw(source), 0x8000, (0x2000,))
