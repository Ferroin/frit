# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''TIC-80 cartridges are a sequence of chunks without a header for the cartridge as a whole.

   Layout of the four byte chunk header (bank and type, little-endian size, and a reserved byte), the defined
   and reserved chunk types, and the size of zero that code and binary chunks use for a full bank of 65536 bytes:
   https://github.com/nesbox/TIC-80/wiki/.tic-File-Format
   https://github.com/nesbox/TIC-80/blob/main/src/cart.c

   The requirement of a program chunk and the limit on the number of chunks are not documented properties of
   the format, so their tests are based on the implementation.

   RetroAchievements identifies cartridges by the MD5 of the whole file:
   https://github.com/RetroAchievements/rcheevos/blob/master/src/rhash/hash.c
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.tic80',
    'frit.core.registry',
    'frit.core.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.tic80 import TIC80
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_TILES: Final = 1
_CODE: Final = 5
_PALETTE: Final = 12
_CODE_ZIP: Final = 16
_DEFAULT: Final = 17
_SCREEN: Final = 18
_BINARY: Final = 19
_PROGRAM: Final = b'function TIC() cls(0) end\n'


def _chunk(chunk_type: int, data: bytes = b'', *, bank: int = 0, size: int | None = None, reserved: int = 0) -> bytes:
    '''Build a chunk with the given type and bank, whose size field describes its data unless given.'''
    size = len(data) & 0xffff if size is None else size

    return bytes((bank << 5 | chunk_type,)) + size.to_bytes(2, 'little') + bytes((reserved,)) + data


def _build_cart(*chunks: bytes) -> bytes:
    '''Build a synthetic cartridge with a default chunk, the given chunks, and a code chunk.'''
    return _chunk(_DEFAULT) + b''.join(chunks) + _chunk(_CODE, _PROGRAM)


@pytest.mark.parametrize('data', (
    _build_cart(),
    _build_cart(_chunk(_TILES, bytes(range(64))), _chunk(_PALETTE, bytes(48)), _chunk(_SCREEN, bytes(0x3fc0))),
    _chunk(_CODE, _PROGRAM),
    _chunk(_CODE, b'x'),
    _chunk(_CODE_ZIP, b'\x78\x9c\x03\x00\x00\x00\x00\x01'),
    _chunk(_BINARY, b'\0asm\x01\0\0\0'),
    _chunk(_CODE, _PROGRAM, reserved=0xff),  # the reserved byte has no meaning
    _chunk(_CODE, bytes(0x1_0000)),  # a full bank, which has a size of zero
    _chunk(_BINARY, bytes(0x1_0000)) + _chunk(_PALETTE, bytes(96)),
    b''.join(_chunk(_CODE, bytes(0x1_0000) if bank < 7 else _PROGRAM, bank=bank) for bank in range(8)),
    _build_cart(*(_chunk(_TILES, bytes(8), bank=bank) for bank in range(8))),
    _build_cart(*(_chunk(chunk_type, b'\x01') for chunk_type in (1, 2, 3, 4, 6, 9, 10, 12, 13, 14, 15, 18, 20))),
))
def test_heuristic(data: bytes, tmp_path: Path) -> None:
    '''Sequences of defined chunks that include a program and end with the file MUST be heuristic matches.'''
    path = tmp_path / 'game.tic'
    path.write_bytes(data)
    assert TIC80.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (TIC80,)
    rom = TIC80(path)
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.parametrize('data', (
    _build_cart() + b'\0',  # too little data for another chunk header
    _build_cart() + b'\0\0\0',
    _build_cart()[:-1],  # last chunk is truncated
    _chunk(_CODE, _PROGRAM, size=len(_PROGRAM) + 1),
    _chunk(_CODE, _PROGRAM, size=0),  # claims a full bank
    _chunk(_PALETTE, bytes(48), size=0) + _chunk(_CODE, _PROGRAM),  # zero is not a full bank for other chunks
    _build_cart(_chunk(0, b'\x01')),  # reserved chunk types
    _build_cart(_chunk(7, b'\x01')),
    _build_cart(_chunk(8, b'\x01')),
    _build_cart(_chunk(11, b'\x01')),
    _build_cart(_chunk(21, b'\x01')),
    _build_cart(_chunk(31, b'\x01')),
    _chunk(_DEFAULT) + _chunk(_TILES, bytes(64)) + _chunk(_PALETTE, bytes(48)),  # no program
    _chunk(_DEFAULT) * 2,
    bytes(0x400),
    b'\xff' * 0x400,
    b'-- title: game\n-- script: lua\nfunction TIC() end\n',  # a project in text format
))
def test_heuristic_rejected(data: bytes, tmp_path: Path) -> None:
    '''Files failing any heuristic check MUST only match by extension.'''
    path = tmp_path / 'game.tic'
    path.write_bytes(data)
    assert TIC80.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert isinstance(TIC80(path), TIC80)


@pytest.mark.parametrize('count, expected', (
    (254, FormatMatch.HEURISTIC_MATCH),
    (255, FormatMatch.HEURISTIC_MATCH),
    (256, FormatMatch.EXTENSION_MATCH),
))
def test_chunk_limit(count: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''Files with more than 256 chunks MUST NOT be examined further.'''
    path = tmp_path / 'game.tic'
    path.write_bytes(_chunk(_DEFAULT) * count + _chunk(_CODE, _PROGRAM))
    assert TIC80.file_match(path) == expected


def test_other_extension(tmp_path: Path) -> None:
    '''Cartridges MUST NOT match without their extension, as they have no header to identify them by.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(_build_cart())
    assert TIC80.file_match(path) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('size, expected', ((4, False), (5, True), (0x10_0000, True)))
def test_size_limits(size: int, expected: bool) -> None:
    '''Cartridges MUST hold at least a chunk header and one byte of data.'''
    assert (size in TIC80.META.file_size) is expected
