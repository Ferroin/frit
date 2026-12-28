# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Atari Lynx cartridge dumps follow the LNX header of the Handy emulator.

   Field layout and values:
   https://github.com/libretro/libretro-handy/blob/master/lynx/cart.h
   https://github.com/libretro/libretro-handy/blob/master/lynx/cart.cpp
   https://github.com/cc65/cc65/blob/master/libsrc/lynx/exehdr.s

   RetroAchievements hash (rc_hash_lynx):
   https://github.com/RetroAchievements/rcheevos/blob/master/src/rhash/hash_rom.c

   The libretro database identifies both kinds of dump by the CRC32 of the whole file.

   Encrypted boot loader layout (block count byte followed by 51-byte blocks), and layout guessed for dumps without a header:
   https://github.com/cc65/cc65/blob/master/libsrc/lynx/bootldr.s
   https://github.com/libretro/libretro-handy/blob/master/lynx/cart.cpp
'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import zlib

lazy from io import BytesIO

import pytest

from frit.core.types.format import FormatMatch
lazy from frit.core.formats.atari import ATARI_LYNX, AtariLynxHeadered, AtariLynxHeaderless, LNXHeader, lynx
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from tests.core.formats.conftest import HeaderFactory

_HEADER_SIZE: Final = 0x40


def _build_header(*, bank0: int = 0x100, bank1: int = 0, version: int = 1, rotation: int = 0, audin: int = 0, eeprom: int = 0) -> bytes:
    '''Build an LNX header from the documented layout.'''
    raw = bytearray(_HEADER_SIZE)
    raw[0:0x4] = b'LYNX'
    raw[0x4:0x6] = bank0.to_bytes(2, 'little')
    raw[0x6:0x8] = bank1.to_bytes(2, 'little')
    raw[0x8:0xa] = version.to_bytes(2, 'little')
    raw[0xa:0x2a] = b'SYNTHETIC LNX'.ljust(32, b'\0')
    raw[0x2a:0x3a] = b'frit'.ljust(16, b'\0')
    raw[0x3a] = rotation
    raw[0x3b] = audin
    raw[0x3c] = eeprom

    return bytes(raw)


def _build_data(size: int) -> bytes:
    '''Build cartridge data that differs from one byte to the next.'''
    return bytes(map(lambda x: (x * 7 + 3) & 0xff, range(size)))


@pytest.mark.parametrize('size, valid', (
    (0x000, True),
    (0x100, True),
    (0x200, True),
    (0x400, True),
    (0x800, True),
    (0x080, False),
    (0x300, False),
    (0x1000, False),
))
def test_page_sizes(size: int, valid: bool) -> None:
    '''Only the page sizes of unused, 64 KiB, 128 KiB, 256 KiB, and 512 KiB banks MUST validate.'''
    assert lynx._validate_page_size(size)[0] is valid


@pytest.mark.parametrize('version, valid', ((1, True), (0, False), (2, False), (0x100, False)))
def test_header_versions(version: int, valid: bool) -> None:
    '''Only version 1 headers MUST validate.'''
    assert lynx._validate_header_version(version)[0] is valid


@pytest.mark.parametrize('value, expected', ((0, 'None'), (1, 'Left'), (2, 'Right'), (3, 'Unknown (3)'), (255, 'Unknown (255)')))
def test_rotation(value: int, expected: str, header_factory: HeaderFactory) -> None:
    '''Rotation codes MUST retain their documented meaning.'''
    assert lynx._parse_rotation(header_factory(frozendict({'Rotation': value}))) == expected


@pytest.mark.parametrize('value, expected', ((0, False), (1, True), (2, False), (3, True)))
def test_audin(value: int, expected: bool, header_factory: HeaderFactory) -> None:
    '''Only the lowest bit of the AUDIN byte MUST be considered.'''
    assert lynx._parse_audin(header_factory(frozendict({'AUDIN': value}))) is expected


@pytest.mark.parametrize('value, expected', (
    (0x00, None),
    (0x01, '93C46 (16-bit)'),
    (0x02, '93C56 (16-bit)'),
    (0x03, '93C66 (16-bit)'),
    (0x04, '93C76 (16-bit)'),
    (0x05, '93C86 (16-bit)'),
    (0x81, '93C46 (8-bit)'),
    (0x85, '93C86 (8-bit)'),
    (0x40, 'SD card storage'),
    (0x41, '93C46 (16-bit), SD card storage'),
    (0xc2, '93C56 (8-bit), SD card storage'),
    (0x06, 'Unknown (0x06)'),
    (0x46, 'Unknown (0x46)'),
    (0x80, 'Unknown (0x80)'),
    (0xc0, 'Unknown (0xc0)'),
))
def test_eeprom(value: int, expected: str | None, header_factory: HeaderFactory) -> None:
    '''EEPROM bits MUST distinguish the chip type, its word size, and SD card storage.'''
    assert lynx._parse_eeprom(header_factory(frozendict({'EEPROM': value}))) == expected


@pytest.mark.parametrize('bank0, bank1, audin, expected', (
    (0x100, 0, 0, 0x1_0000),
    (0x200, 0, 0, 0x2_0000),
    (0x400, 0, 0, 0x4_0000),
    (0x800, 0, 0, 0x8_0000),
    (0x400, 0x100, 0, 0x5_0000),
    (0x400, 0, 1, 0x8_0000),
    (0x800, 0x800, 1, 0x20_0000),
    (0, 0, 1, 0),
))
def test_rom_size(bank0: int, bank1: int, audin: int, expected: int, header_factory: HeaderFactory) -> None:
    '''Each bank MUST count as 256 pages, doubled when AUDIN selects a second copy.'''
    header = header_factory(frozendict({'Bank 0 Page Size': bank0, 'Bank 1 Page Size': bank1, 'AUDIN': audin}))
    assert lynx._parse_rom_size(header) == expected


@pytest.mark.parametrize('size, actual, valid', (
    (0, 0x40, False),
    (0, 0x41, False),
    (0x1_0000, 0x1_0040, True),
    (0x1_0000, 0x41, True),
    (0x1_0000, 0x1_0041, False),
))
def test_rom_size_validation(size: int, actual: int, valid: bool, header_factory: HeaderFactory) -> None:
    '''Data after the 64-byte header MUST fit in the cartridge, but MAY be shorter than it.'''
    assert lynx._validate_rom_size(size, header_factory(frozendict()), BytesIO(b'\0' * actual))[0] is valid


def test_synthetic_headered_cartridge(tmp_path: Path) -> None:
    '''Documented LNX offsets MUST parse together in an actual headered cartridge.'''
    data = _build_data(0x1_0000)
    raw = _build_header(bank0=0x100, rotation=2, audin=0, eeprom=0x81) + data
    path = tmp_path / 'synthetic.lnx'
    path.write_bytes(raw)
    assert AtariLynxHeadered.file_match(path) is FormatMatch.FULL_MATCH
    assert AtariLynxHeaderless.file_match(path) is FormatMatch.NO_MATCH
    assert ATARI_LYNX.file_match(path) is FormatMatch.FULL_MATCH
    rom = ATARI_LYNX(path)
    assert type(rom) is AtariLynxHeadered
    assert len(rom.copier_header.raw) == _HEADER_SIZE
    assert rom.copier_header['Bank 0 Page Size'].value == 0x100
    assert rom.copier_header['Bank 1 Page Size'].value == 0
    assert rom.copier_header['Header Version'].value == 1
    assert rom.copier_header['Cart Name'].value == 'SYNTHETIC LNX'
    assert rom.copier_header['Manufacturer'].value == 'frit'
    assert rom.copier_header['Rotation'].value == 'Right'
    assert rom.copier_header['AUDIN'].value is False
    assert rom.copier_header['EEPROM'].value == '93C46 (8-bit)'
    assert rom.copier_header['ROM Size'].value == 0x1_0000
    assert rom.headers_ok is True
    assert rom['data'].size == 0x1_0000
    assert canonical_files(rom) == {'.lyx': data}
    assert rom.hashes['md5'] == hashlib.md5(raw).hexdigest()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(raw):08X}|crc'


def test_truncated_headered_cartridge(tmp_path: Path) -> None:
    '''An image holding less data than its cartridge MUST still match fully.'''
    path = tmp_path / 'short.lnx'
    path.write_bytes(_build_header(bank0=0x400) + _build_data(0x1234))
    assert AtariLynxHeadered.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariLynxHeadered(path)
    assert rom.copier_header['ROM Size'].value == 0x4_0000
    assert rom['data'].size == 0x1234


def test_oversized_headered_cartridge(tmp_path: Path) -> None:
    '''An image holding more data than its cartridge MUST be reported as a size mismatch.'''
    path = tmp_path / 'long.lnx'
    path.write_bytes(_build_header(bank0=0x100) + _build_data(0x1_0001))
    assert AtariLynxHeadered.file_match(path) is FormatMatch.SIZE_MISMATCH


@pytest.mark.parametrize('header', (
    _build_header(bank0=0x300),
    _build_header(bank1=0x080),
    _build_header(version=2),
    _build_header(rotation=3),
    _build_header(eeprom=0x06),
))
def test_invalid_header_fields(header: bytes, tmp_path: Path) -> None:
    '''Undocumented field values MUST reduce the match without rejecting the header.'''
    path = tmp_path / 'invalid.lnx'
    path.write_bytes(header + _build_data(0x100))
    assert AtariLynxHeadered.file_match(path) is FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert AtariLynxHeadered(path).headers_ok is False


def test_missing_magic(tmp_path: Path) -> None:
    '''A file without the magic text MUST NOT be accepted as a headered cartridge.'''
    path = tmp_path / 'raw.lnx'
    path.write_bytes(b'LYNY' + _build_header()[0x4:] + _build_data(0x100))
    assert AtariLynxHeadered.file_match(path) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('size, expected', (
    (_HEADER_SIZE, FormatMatch.INVALID),
    (_HEADER_SIZE + 1, FormatMatch.FULL_MATCH),
))
def test_headered_minimum_size(size: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''A headered cartridge MUST hold data beyond its header.'''
    path = tmp_path / 'tiny.lnx'
    path.write_bytes((_build_header() + b'\xff')[:size])
    assert AtariLynxHeadered.file_match(path) is expected


@pytest.mark.parametrize('size, expected', (
    (1, True),
    (0x2_0000, True),
    (0x20_0000, True),
    (0x20_0001, False),
))
def test_size_limits(size: int, expected: bool) -> None:
    '''Dumps MUST NOT exceed two 512 KiB banks with an AUDIN copy of each.'''
    assert (size in AtariLynxHeaderless.META.file_size) is expected
    assert (size + _HEADER_SIZE in AtariLynxHeadered.META.file_size) is expected


def test_headerless_cartridge(tmp_path: Path) -> None:
    '''A headerless dump MUST be identified by its extension and hashed as a whole.'''
    data = _build_data(0x2_0000)
    path = tmp_path / 'synthetic.lyx'
    path.write_bytes(data)
    assert AtariLynxHeaderless.file_match(path) is FormatMatch.EXTENSION_MATCH
    assert AtariLynxHeadered.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert ATARI_LYNX.file_match(path) is FormatMatch.EXTENSION_MATCH
    rom = ATARI_LYNX(path)
    assert type(rom) is AtariLynxHeaderless
    assert rom['data'].size == 0x2_0000
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'


def _build_raw(size: int, *, count: int = 0xff, block: bytes | None = None) -> bytes:
    '''Build a headerless dump starting with a block count byte and a loader block.'''
    block = _build_data(0x33) if block is None else block

    return bytes((count,)) + block + _build_data(size - 1 - len(block))


@pytest.mark.parametrize('size', (0x1_0000, 0x2_0000, 0x4_0000, 0x8_0000))
@pytest.mark.parametrize('count', (0xff, 0xf8))
def test_headerless_heuristic(size: int, count: int, tmp_path: Path) -> None:
    '''Full bank dumps that start with an encrypted boot loader MUST be heuristic matches.'''
    path = tmp_path / 'game.lyx'
    path.write_bytes(_build_raw(size, count=count))
    assert AtariLynxHeaderless.file_match(path) is FormatMatch.HEURISTIC_MATCH
    assert ATARI_LYNX.file_match(path) is FormatMatch.HEURISTIC_MATCH
    assert type(ATARI_LYNX(path)) is AtariLynxHeaderless


@pytest.mark.parametrize('size, count, block', (
    (0x1_8000, 0xff, None),            # not a full bank
    (0x1_0000, 0x00, None),            # no blocks, as in an unencrypted dump
    (0x1_0000, 0xf7, None),            # implausibly many blocks
    (0x1_0000, 0xff, b'\xff' * 0x33),  # padding instead of encrypted data
    (0x1_0000, 0xff, bytes(range(31)) + b'\0' * 20),  # too little variation
))
def test_headerless_heuristic_rejected(size: int, count: int, block: bytes | None, tmp_path: Path) -> None:
    '''Headerless dumps failing any heuristic check MUST NOT be heuristic matches.'''
    path = tmp_path / 'game.lyx'
    path.write_bytes(_build_raw(size, count=count, block=block))
    assert AtariLynxHeaderless.file_match(path) is FormatMatch.EXTENSION_MATCH


def test_headerless_heuristic_minimum_variation(tmp_path: Path) -> None:
    '''A loader block with just enough distinct byte values MUST be a heuristic match.'''
    path = tmp_path / 'game.lyx'
    path.write_bytes(_build_raw(0x1_0000, block=bytes(range(32)) + b'\0' * 19))
    assert AtariLynxHeaderless.file_match(path) is FormatMatch.HEURISTIC_MATCH


def test_headerless_heuristic_tiny_file(tmp_path: Path) -> None:
    '''A dump shorter than the boot loader MUST NOT be a heuristic match.'''
    path = tmp_path / 'game.lyx'
    path.write_bytes(b'\xff')
    assert AtariLynxHeaderless.file_match(path) is FormatMatch.EXTENSION_MATCH


def test_retroachievements_hash_requires_null_after_magic(tmp_path: Path) -> None:
    '''rcheevos compares five bytes, so a bank 0 page size with a nonzero low byte MUST keep the header in the hash.'''
    raw = _build_header(bank0=0x101) + _build_data(0x100)
    path = tmp_path / 'odd.lnx'
    path.write_bytes(raw)
    assert AtariLynxHeadered(path).hashes['retroachievements_hash'] == hashlib.md5(raw).hexdigest()


def test_strip_header(tmp_path: Path) -> None:
    '''Converting a headered dump to a headerless one MUST remove exactly the 64-byte header.'''
    data = _build_data(0x1_0000)
    path = tmp_path / 'synthetic.lnx'
    path.write_bytes(_build_header() + data)
    target = tmp_path / 'synthetic.lyx'
    AtariLynxHeaderless.convert(AtariLynxHeadered(path), target)
    assert target.read_bytes() == data


def test_registry_ids() -> None:
    '''Every format ID and alias MUST resolve to its format.'''
    for alias in ('atari-lynx-lnx', 'lynx-lnx'):
        assert FORMAT_REGISTRY[alias] is AtariLynxHeadered

    for alias in ('atari-lynx-raw', 'lynx-raw', 'atari-lynx-lyx', 'lynx-lyx'):
        assert FORMAT_REGISTRY[alias] is AtariLynxHeaderless

    for alias in ('atari-lynx-bll', 'lynx-bll', 'atari-lynx-bs93', 'lynx-bs93'):
        assert FORMAT_REGISTRY[alias] is lynx.AtariLynxBLL

    for alias in ('atari-lynx-lnx2', 'lynx-lnx2'):
        assert FORMAT_REGISTRY[alias] is lynx.AtariLynxLNX2

    for alias in ('atari-lynx', 'lynx'):
        assert FORMAT_REGISTRY[alias] is ATARI_LYNX

    assert ATARI_LYNX.META.file_extensions == frozenset({'.bll', '.com', '.lnx', '.lyx', '.o'})
    assert LNXHeader.META.size == _HEADER_SIZE


@pytest.mark.parametrize('name', ('prog.o', 'prog.bll', 'prog.com'))
def test_bll_program(name: str, tmp_path: Path) -> None:
    '''Valid BLL / BS93 programs MUST match and parse their header fields.'''
    payload = bytes(range(64))
    header = b'\x80\x08' + (0x0200).to_bytes(2, 'big') + (len(payload) + 10).to_bytes(2, 'big') + b'BS93'
    raw = header + payload
    path = tmp_path / name
    path.write_bytes(raw)

    assert lynx.AtariLynxBLL.file_match(path) is FormatMatch.FULL_MATCH
    rom = lynx.AtariLynxBLL(path)
    hdr = rom.headers['BLL Header']
    assert hdr['Load Address'].value == 0x0200
    assert hdr['Length'].value == len(payload) + 10
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(raw, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(raw):08X}|crc'


def test_bll_rejected(tmp_path: Path) -> None:
    '''Files without the 80 08 ... BS93 header MUST NOT match BLL.'''
    path = tmp_path / 'bad.bll'
    path.write_bytes(b'\x00' * 32)
    assert lynx.AtariLynxBLL.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_lnx2_cartridge_and_convert(tmp_path: Path) -> None:
    '''Valid LNX2 cartridges MUST match, parse header fields, and convert to raw.'''
    payload = _build_data(0x1_0000)
    hdr = bytearray(64)
    hdr[0:4] = b'LNX2'
    hdr[4:6] = (1).to_bytes(2, 'little')
    hdr[6:10] = bytes((0x01, 0x00, 0x00, 0x00))
    hdr[10:42] = b'SYNTHETIC LNX2'.ljust(32, b'\x00')
    hdr[42:58] = b'frit'.ljust(16, b'\x00')
    hdr[58] = 1
    hdr[59] = 0x02
    raw = bytes(hdr) + payload
    path = tmp_path / 'synthetic_v2.lnx'
    path.write_bytes(raw)

    assert lynx.AtariLynxLNX2.file_match(path) is FormatMatch.FULL_MATCH
    assert AtariLynxHeadered.file_match(path) is FormatMatch.BAD_STRUCTURE
    rom = lynx.AtariLynxLNX2(path)
    assert rom.copier_header['Version'].value == 1
    assert rom.copier_header['Bank 0 Descriptor'].value == 0x01
    assert rom.copier_header['Cartridge Name'].value == 'SYNTHETIC LNX2'
    assert rom.copier_header['Manufacturer'].value == 'frit'
    assert rom.copier_header['Rotation'].value == 'Left'
    assert rom.copier_header['Hardware Flags'].value == 0x02
    assert canonical_files(rom) == {'.lyx': payload}
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(raw, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(raw):08X}|crc'

    out = tmp_path / 'converted.lyx'
    AtariLynxHeaderless.convert(rom, out)
    assert out.read_bytes() == payload


def test_lnx2_invalid_version(tmp_path: Path) -> None:
    '''LNX2 headers with unsupported versions MUST NOT fully match.'''
    hdr = bytearray(64)
    hdr[0:4] = b'LNX2'
    hdr[4:6] = (2).to_bytes(2, 'little')
    path = tmp_path / 'badver.lnx'
    path.write_bytes(bytes(hdr) + b'\x00' * 128)
    assert lynx.AtariLynxLNX2.file_match(path) is FormatMatch.PARTIAL_STRUCTURE_MATCH
