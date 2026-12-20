# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Commodore 128 cartridge formats.

   Synthetic CRT images follow the CRT chapter of the VICE file formats
   specification, including its generic 8 KiB, 16 KiB, and 32 KiB function ROM
   samples, whose ROMs carry the `CBM` module signature at offset 0x07.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats._platform import Platform
from frit.core.types.format import FormatMatch
from tests.core.formats.commodore.helpers import chip, crt, rom_data
from tests.upstream_ids import check_ids
lazy from frit.core.formats.commodore.c128 import C128CRT, COMMODORE_128, C128Raw

if TYPE_CHECKING:
    from pathlib import Path

_C128: bytes = b'C128 CARTRIDGE  '
_MODULE: bytes = b'\x4c\x0a\x80\x4c\x0a\x80\x02CBM'


@pytest.mark.parametrize('chips', (
    (chip(rom_data(0x2000, signature=_MODULE)),),
    (chip(rom_data(0x4000, signature=_MODULE)),),
    (chip(rom_data(0x4000, signature=_MODULE)), chip(rom_data(0x4000), address=0xc000)),
))
def test_crt_generic(chips: tuple[bytes, ...], tmp_path: Path) -> None:
    '''Generic C128 CRT images MUST match fully and expose their header and CHIP packets.'''
    data = crt(_C128, chips, game=0, version=0x0200, name=b'Generic C128 Cartridge')
    path = tmp_path / 'function.crt'
    path.write_bytes(data)

    assert C128CRT.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(C128CRT, FormatMatch.FULL_MATCH)]

    rom = C128CRT(path)
    header = rom.headers['CRT Header']
    assert header['Cartridge Name'].value == 'Generic C128 Cartridge'
    assert header['Hardware Type'].value == 'Generic cartridge'
    assert header['Version'].value == 0x0200
    assert rom.META.platform == Platform.COMMODORE_128
    assert [c.load_address for c in rom.chips] == [0x8000, 0xc000][:len(chips)]
    check_ids(rom, data)
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'


@pytest.mark.parametrize('hardware_type, name', ((1, 'Warpspeed128'), (5, 'Gmod2-C128')))
def test_crt_hardware_types(hardware_type: int, name: str, tmp_path: Path) -> None:
    '''C128 hardware types MUST be reported by name.'''
    path = tmp_path / 'cart.crt'
    path.write_bytes(crt(_C128, (chip(rom_data(0x4000)),), hardware_type=hardware_type, version=0x0200))
    assert C128CRT(path).headers['CRT Header']['Hardware Type'].value == name


@pytest.mark.parametrize('signature, hardware_type, expected', (
    (_C128, 6, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'C64 CARTRIDGE   ', 0, FormatMatch.BAD_STRUCTURE),
))
def test_crt_rejected(signature: bytes, hardware_type: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''Unknown C128 hardware types and CRT images for other machines MUST NOT match.'''
    path = tmp_path / 'bad.crt'
    path.write_bytes(crt(signature, (chip(rom_data(0x4000)),), hardware_type=hardware_type, version=0x0200))
    assert C128CRT.file_match(path) == expected


@pytest.mark.parametrize('size', (0x2000, 0x4000, 0x6000, 0x8000))
def test_raw_valid(size: int, tmp_path: Path) -> None:
    '''Raw C128 function ROM dumps with the CBM module signature MUST match and expose their module ID.'''
    data = rom_data(size, signature=_MODULE)
    path = tmp_path / 'function.rom'
    path.write_bytes(data)

    assert C128Raw.file_match(path) == FormatMatch.FULL_MATCH
    assert COMMODORE_128.file_match(path) == FormatMatch.FULL_MATCH
    assert C128Raw.file_match(path, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH
    rom = C128Raw(path)
    assert rom.headers['Function ROM Header']['Module ID'].value == 2
    assert rom.META.platform == Platform.COMMODORE_128
    check_ids(rom, data)


@pytest.mark.parametrize('data, expected', (
    (rom_data(0x4000), FormatMatch.BAD_STRUCTURE),
    (rom_data(0x4000, signature=_MODULE[:7] + b'cbm'), FormatMatch.BAD_STRUCTURE),
    (rom_data(0x1000, signature=_MODULE), FormatMatch.INVALID),
    (rom_data(0x5000, signature=_MODULE), FormatMatch.INVALID),
    (rom_data(0xa000, signature=_MODULE), FormatMatch.INVALID),
))
def test_raw_rejected(data: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''Dumps without the CBM module signature or of other sizes MUST NOT match.'''
    path = tmp_path / 'bad.bin'
    path.write_bytes(data)
    assert C128Raw.file_match(path) == expected


@pytest.mark.parametrize('size, addresses', ((0x2000, [0x8000]), (0x4000, [0x8000]), (0x6000, [0x8000, 0xc000]), (0x8000, [0x8000, 0xc000])))
def test_convert_raw_to_crt(size: int, addresses: list[int], tmp_path: Path) -> None:
    '''Raw function ROMs MUST convert to generic CRT images with ROML and ROMH chips that convert back unchanged.'''
    data = rom_data(size, signature=_MODULE)
    source = tmp_path / 'function.rom'
    source.write_bytes(data)
    target = tmp_path / 'function.crt'

    C128CRT.convert(C128Raw(source), target)
    chips = (chip(data[:0x4000]),) + ((chip(data[0x4000:], address=0xc000),) if size > 0x4000 else ())
    assert target.read_bytes() == crt(_C128, chips, game=0, name=b'', version=0x0200)
    rom = C128CRT(target)
    assert [c.load_address for c in rom.chips] == addresses

    back = tmp_path / 'back.rom'
    C128Raw.convert(rom, back)
    assert back.read_bytes() == data


@pytest.mark.parametrize('chips, message', (
    ((chip(rom_data(0x2000, signature=_MODULE)), chip(rom_data(0x2000), address=0xc000)), 'contiguous'),
    ((chip(rom_data(0x4000)),), 'CBM module'),
))
def test_convert_crt_to_raw_rejected(chips: tuple[bytes, ...], message: str, tmp_path: Path) -> None:
    '''CRT images that do not hold one function ROM image MUST NOT convert to raw dumps.'''
    source = tmp_path / 'function.crt'
    source.write_bytes(crt(_C128, chips, version=0x0200))
    with pytest.raises(ValueError, match=message):
        C128Raw.convert(C128CRT(source), tmp_path / 'function.rom')
