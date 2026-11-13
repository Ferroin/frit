# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for heuristic detection of Atari 2600 ROMs.

   The synthetic ROMs used here follow the 6502 instruction encoding and
   the bank switching hotspots documented in Kevin Horton's "Cart
   Information" (bankswitching) notes for the Atari 2600.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file',
    'frit.core.formats.atari.a2600',
    'frit.core.types.format',
    'pytest',
    'typing',
    'zipfile',
)

from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest

from frit.core.file import open_file
from frit.core.formats.atari.a2600 import Atari2600
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_NOP: Final = 0xea
_SEI: Final = 0x78
_STA_WSYNC: Final = b'\x85\x02'


def _rom(size: int, *, vector: int = 0xf000, entry: int = _SEI, wsync: bool = True, code: bytes = b'') -> bytes:
    '''Build a synthetic ROM whose last bank starts with `entry`, then `code`, and ends with the reset vector.'''
    data = bytearray([_NOP]) * size
    start = size - min(size, 4096)
    body = bytes([entry]) + (_STA_WSYNC if wsync else b'') + code
    data[start:start + len(body)] = body
    data[-4:-2] = vector.to_bytes(2, 'little')
    return bytes(data)


def _match(tmp_path: Path, data: bytes, name: str = 'game.bin') -> FormatMatch:
    path = tmp_path / name
    path.write_bytes(data)
    return Atari2600.file_match(path)


@pytest.mark.parametrize('size, vector', (
    (2048, 0xf800),
    (2048, 0x1000),
    (4096, 0xf000),
    (4096, 0x1000),
))
def test_unbanked(size: int, vector: int, tmp_path: Path) -> None:
    '''Unbanked 2 and 4 KiB ROMs with a plausible entry point MUST be heuristic matches.'''
    data = bytearray(_rom(size))
    data[vector & (size - 1)] = _SEI
    assert _match(tmp_path, bytes(data)) == FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('name', ('game.a26', 'game.bin'))
def test_heuristic_above_extension(name: str, tmp_path: Path) -> None:
    '''A heuristic match MUST replace both possible and extension matches.'''
    assert _match(tmp_path, _rom(4096), name) == FormatMatch.HEURISTIC_MATCH


def test_ranking() -> None:
    '''HEURISTIC_MATCH MUST rank above EXTENSION_MATCH and below every structural match.'''
    assert FormatMatch.EXTENSION_MATCH < FormatMatch.HEURISTIC_MATCH < FormatMatch.PARTIAL_STRUCTURE_MATCH


def test_bad_entry_opcode(tmp_path: Path) -> None:
    '''Unbanked ROMs whose reset vector points at an implausible instruction MUST NOT be heuristic matches.'''
    assert _match(tmp_path, _rom(4096, entry=_NOP)) == FormatMatch.POSSIBLE_MATCH


def test_vector_outside_cartridge(tmp_path: Path) -> None:
    '''ROMs whose reset vector points outside the cartridge address space MUST NOT be heuristic matches.'''
    assert _match(tmp_path, _rom(4096, vector=0x0f00)) == FormatMatch.POSSIBLE_MATCH


def test_no_wsync(tmp_path: Path) -> None:
    '''ROMs that never write to WSYNC MUST NOT be heuristic matches.'''
    assert _match(tmp_path, _rom(4096, wsync=False)) == FormatMatch.POSSIBLE_MATCH


def test_zero_filled(tmp_path: Path) -> None:
    '''Zero-filled files MUST NOT be heuristic matches.'''
    assert _match(tmp_path, b'\0' * 4096, 'game.a26') == FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize('size, hotspot', (
    (8 * 1024, 0x1ff8),   # F8
    (8 * 1024, 0xfff9),   # F8, mirrored
    (8 * 1024, 0x1fe0),   # E0
    (8 * 1024, 0x1ff7),   # E0
    (12 * 1024, 0x1ffa),  # FA
    (16 * 1024, 0x1ff6),  # F6
    (16 * 1024, 0x1fe7),  # E7
    (16 * 1024, 0x1feb),  # E7 RAM bank
    (32 * 1024, 0x1ff4),  # F4
    (32 * 1024, 0x1ffb),  # F4
    (64 * 1024, 0x1fe0),  # EF
    (64 * 1024, 0x1fef),  # EF
))
@pytest.mark.parametrize('opcode', (0x8d, 0xad, 0x2c))
def test_hotspot_banked(size: int, hotspot: int, opcode: int, tmp_path: Path) -> None:
    '''ROMs accessing the hotspots of a common banking scheme for their size MUST be heuristic matches.'''
    access = bytes([opcode]) + hotspot.to_bytes(2, 'little')
    assert _match(tmp_path, _rom(size, code=access * 2)) == FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('size', (8 * 1024, 10 * 1024, 32 * 1024))
def test_tigervision(size: int, tmp_path: Path) -> None:
    '''Tigervision (3F) ROMs writing to $3F MUST be heuristic matches.'''
    assert _match(tmp_path, _rom(size, code=b'\x85\x3f\x86\x3f')) == FormatMatch.HEURISTIC_MATCH


def test_single_hotspot_access(tmp_path: Path) -> None:
    '''A single hotspot access MUST NOT be enough for a heuristic match.'''
    assert _match(tmp_path, _rom(8 * 1024, code=b'\x8d\xf8\x1f')) == FormatMatch.POSSIBLE_MATCH


@pytest.mark.parametrize('size, hotspot', (
    (8 * 1024, 0x1ffa),   # outside both F8 and E0
    (16 * 1024, 0x1ff4),  # F4 only
    (32 * 1024, 0x1ff8 - 0x1000),  # not in cartridge space
))
def test_wrong_hotspot(size: int, hotspot: int, tmp_path: Path) -> None:
    '''Accesses to addresses that are not hotspots for the ROM size MUST NOT produce a heuristic match.'''
    access = b'\x8d' + hotspot.to_bytes(2, 'little')
    assert _match(tmp_path, _rom(size, code=access * 2)) == FormatMatch.POSSIBLE_MATCH


@pytest.mark.parametrize('size', (1024, 3 * 1024, 9 * 1024))
def test_unknown_sizes(size: int, tmp_path: Path) -> None:
    '''ROMs of sizes without a known layout MUST NOT be heuristic matches.'''
    assert _match(tmp_path, _rom(size, code=b'\x8d\xf8\x1f' * 2)) == FormatMatch.POSSIBLE_MATCH


def test_extension_mismatch_not_checked(tmp_path: Path) -> None:
    '''Files whose extension does not match MUST NOT be heuristic matches.'''
    assert _match(tmp_path, _rom(4096), 'game.md') == FormatMatch.NO_MATCH


def test_open_file_position_preserved(tmp_path: Path) -> None:
    '''Matching an already opened file MUST preserve its position.'''
    path = tmp_path / 'game.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr('game.a26', _rom(4096))

    with open_file(path / 'game.a26') as file:
        file.file.seek(5)
        assert Atari2600._match_format(file) == FormatMatch.HEURISTIC_MATCH
        assert file.file.tell() == 5
