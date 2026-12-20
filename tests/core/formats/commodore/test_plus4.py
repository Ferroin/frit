# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Commodore Plus/4 and C16 cartridge formats.

   Synthetic CRT images follow the CRT chapter of the VICE file formats
   specification, including its generic 32 KiB C1 sample, whose ROM carries
   the `CBM` module signature at offset 0x07. Generic cartridges use bank 1
   for the C2 sockets.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats._platform import Platform
from frit.core.types.format import FormatMatch
from tests.core.formats.commodore.helpers import chip, crt, rom_data
from tests.upstream_ids import check_ids
lazy from frit.core.formats.commodore.plus4 import COMMODORE_PLUS4, Plus4CRT, Plus4Raw, _convert_crt_to_raw

if TYPE_CHECKING:
    from pathlib import Path

_PLUS4: bytes = b'PLUS4 CARTRIDGE '
_MODULE: bytes = b'\x4c\x47\x80\x4c\xf4\x80\x06CBM'


@pytest.mark.parametrize('chips', (
    (chip(rom_data(0x4000, signature=_MODULE)),),
    (chip(rom_data(0x4000, signature=_MODULE)), chip(rom_data(0x4000), address=0xc000)),
    (chip(rom_data(0x4000, signature=_MODULE)), chip(rom_data(0x4000), address=0x8000, bank=1)),
))
def test_crt_generic(chips: tuple[bytes, ...], tmp_path: Path) -> None:
    '''Generic Plus/4 CRT images MUST match fully and expose their header and CHIP packets.'''
    data = crt(_PLUS4, chips, game=0, version=0x0200, name=b'VICE CART')
    path = tmp_path / 'cart.crt'
    path.write_bytes(data)

    assert Plus4CRT.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(Plus4CRT, FormatMatch.FULL_MATCH)]

    rom = Plus4CRT(path)
    header = rom.headers['CRT Header']
    assert header['Cartridge Name'].value == 'VICE CART'
    assert header['Hardware Type'].value == 'Generic cartridge'
    assert rom.META.platform == Platform.COMMODORE_PLUS4
    assert len(rom.chips) == len(chips)
    check_ids(rom, data)
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'


def test_crt_banked(tmp_path: Path) -> None:
    '''Banked Plus/4 cartridges MUST report their hardware type and every bank.'''
    path = tmp_path / 'magic.crt'
    path.write_bytes(crt(_PLUS4, tuple(chip(rom_data(0x4000), bank=bank) for bank in range(8)), hardware_type=1, version=0x0200))
    rom = Plus4CRT(path)
    assert rom.headers['CRT Header']['Hardware Type'].value == 'C264 Magic Cart'
    assert [c.bank for c in rom.chips] == list(range(8))


@pytest.mark.parametrize('signature, hardware_type, expected', (
    (_PLUS4, 5, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'VIC20 CARTRIDGE ', 0, FormatMatch.BAD_STRUCTURE),
))
def test_crt_rejected(signature: bytes, hardware_type: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''Unknown Plus/4 hardware types and CRT images for other machines MUST NOT match.'''
    path = tmp_path / 'bad.crt'
    path.write_bytes(crt(signature, (chip(rom_data(0x4000)),), hardware_type=hardware_type, version=0x0200))
    assert Plus4CRT.file_match(path) == expected


@pytest.mark.parametrize('size', (0x2000, 0x4000, 0x8000, 0xa000, 0x10000))
def test_raw_valid(size: int, tmp_path: Path) -> None:
    '''Raw Plus/4 cartridge dumps with the CBM module signature MUST match and expose their module ID.'''
    data = rom_data(size, signature=_MODULE)
    path = tmp_path / 'cart.bin'
    path.write_bytes(data)

    assert Plus4Raw.file_match(path) == FormatMatch.FULL_MATCH
    assert COMMODORE_PLUS4.file_match(path) == FormatMatch.FULL_MATCH
    rom = Plus4Raw(path)
    assert rom.headers['Cartridge ROM Header']['Module ID'].value == 6
    assert rom.META.platform == Platform.COMMODORE_PLUS4
    check_ids(rom, data)


@pytest.mark.parametrize('data, expected', (
    (rom_data(0x4000), FormatMatch.BAD_STRUCTURE),
    (rom_data(0x1000, signature=_MODULE), FormatMatch.INVALID),
    (rom_data(0x5000, signature=_MODULE), FormatMatch.INVALID),
    (rom_data(0x12000, signature=_MODULE), FormatMatch.INVALID),
))
def test_raw_rejected(data: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''Dumps without the CBM module signature or of other sizes MUST NOT match.'''
    path = tmp_path / 'bad.bin'
    path.write_bytes(data)
    assert Plus4Raw.file_match(path) == expected


@pytest.mark.parametrize('size, sockets', (
    (0x2000, [(0, 0x8000, 0x2000)]),
    (0x4000, [(0, 0x8000, 0x4000)]),
    (0x8000, [(0, 0x8000, 0x4000), (0, 0xc000, 0x4000)]),
    (0xa000, [(0, 0x8000, 0x4000), (0, 0xc000, 0x4000), (1, 0x8000, 0x2000)]),
    (0x10000, [(0, 0x8000, 0x4000), (0, 0xc000, 0x4000), (1, 0x8000, 0x4000), (1, 0xc000, 0x4000)]),
))
def test_convert_raw_to_crt(size: int, sockets: list[tuple[int, int, int]], tmp_path: Path) -> None:
    '''Raw dumps MUST convert to generic CRT images with one chip per socket that convert back unchanged.'''
    data = rom_data(size, signature=_MODULE)
    source = tmp_path / 'cart.bin'
    source.write_bytes(data)
    target = tmp_path / 'cart.crt'

    Plus4CRT.convert(Plus4Raw(source), target)
    rom = Plus4CRT(target)
    assert rom.headers['CRT Header']['Version'].value == 0x0200
    assert [(c.bank, c.load_address, c.size) for c in rom.chips] == sockets

    back = tmp_path / 'back.bin'
    Plus4Raw.convert(rom, back)
    assert back.read_bytes() == data


def test_convert_unordered_crt_to_raw(tmp_path: Path) -> None:
    '''CHIP packets MUST be placed in raw dump order whatever order the CRT image stores them in.'''
    low = rom_data(0x4000, signature=_MODULE)
    high = rom_data(0x4000)[::-1]
    source = tmp_path / 'cart.crt'
    source.write_bytes(crt(_PLUS4, (chip(high, address=0xc000), chip(low)), version=0x0200))
    target = tmp_path / 'cart.bin'
    Plus4Raw.convert(Plus4CRT(source), target)
    assert target.read_bytes() == low + high


@pytest.mark.parametrize('chips, hardware_type, message', (
    ((chip(rom_data(0x4000, signature=_MODULE)),), 1, 'generic'),
    ((chip(rom_data(0x4000, signature=_MODULE)), chip(rom_data(0x4000), bank=1)), 0, 'in order'),
    ((chip(rom_data(0x2000, signature=_MODULE)), chip(rom_data(0x4000), address=0xc000)), 0, 'sizes'),
    ((chip(rom_data(0x1000, signature=_MODULE)),), 0, 'sizes'),
    ((chip(rom_data(0x4000)),), 0, 'CBM module'),
))
def test_convert_crt_to_raw_rejected(chips: tuple[bytes, ...], hardware_type: int, message: str, tmp_path: Path) -> None:
    '''CRT images that do not fill the sockets of a raw dump MUST NOT convert.'''
    source = tmp_path / 'cart.crt'
    source.write_bytes(crt(_PLUS4, chips, hardware_type=hardware_type, version=0x0200))
    target = tmp_path / 'cart.bin'
    with pytest.raises(ValueError, match=message):
        Plus4Raw.convert(Plus4CRT(source), target)
    assert not target.exists()


def test_convert_requires_plus4_crt(tmp_path: Path) -> None:
    '''Conversion to raw dumps MUST reject sources that are not Plus/4 CRT images.'''
    source = tmp_path / 'cart.bin'
    source.write_bytes(rom_data(0x4000, signature=_MODULE))
    with pytest.raises(ValueError, match='not a Plus/4 CRT'):
        _convert_crt_to_raw(Plus4Raw(source), tmp_path / 'out.bin')
