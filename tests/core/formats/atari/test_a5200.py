# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for heuristic detection of Atari 5200 ROMs.

   The synthetic ROMs used here follow the 5200 memory map from the
   Atari 5200 hardware documentation: cartridge ROM ending at $BFFF with
   the start address at $BFFE, GTIA at $C000, ANTIC at $D400, and POKEY
   at $E800.'''

from typing import TYPE_CHECKING
lazy import hashlib

import pytest

lazy from frit.core.formats.atari.a5200 import Atari5200
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_SEI: Final = 0x78
_STA_NMIEN: Final = b'\x8d\x0e\xd4'
_STA_AUDCTL: Final = b'\x8d\x08\xe8'
_STA_COLBK: Final = b'\x8d\x1a\xc0'


def _rom(size: int, *, start: int = 0x8000, entry: int = _SEI, code: bytes = _STA_NMIEN + _STA_AUDCTL) -> bytes:
    '''Build a synthetic ROM with `entry` and `code` at its start address.'''
    data = bytearray(b'\xea') * size
    offset = start & (size - 1)
    body = bytes([entry]) + code
    data[offset:offset + len(body)] = body
    data[-2:] = start.to_bytes(2, 'little')
    return bytes(data)


def _match(tmp_path: Path, data: bytes, name: str = 'game.a52') -> FormatMatch:
    path = tmp_path / name
    path.write_bytes(data)
    return Atari5200.file_match(path)


@pytest.mark.parametrize('size, start', (
    (4 * 1024, 0xb000),
    (8 * 1024, 0xa000),
    (16 * 1024, 0x8000),
    (16 * 1024, 0x4000),  # mirrored
    (32 * 1024, 0x4000),
    (32 * 1024, 0xbfe0),
))
@pytest.mark.parametrize('name', ('game.a52', 'game.bin'))
def test_heuristic(size: int, start: int, name: str, tmp_path: Path) -> None:
    '''ROMs that start properly and access the 5200 custom chips MUST be heuristic matches.'''
    data = _rom(size, start=start)
    assert _match(tmp_path, data, name) == FormatMatch.HEURISTIC_MATCH
    assert Atari5200(tmp_path / name).hashes['retroachievements_hash'] == hashlib.md5(data, usedforsecurity=False).hexdigest()


@pytest.mark.parametrize('code', (
    _STA_NMIEN + _STA_COLBK,
    _STA_COLBK * 2,
    b'\xad\x0e\xd4\x2c\x0f\xe8',  # LDA and BIT
    b'\x9d\x00\xc0\x99\x0f\xd4',  # STA abs,X and abs,Y
))
def test_hardware_accesses(code: bytes, tmp_path: Path) -> None:
    '''Accesses to any of GTIA, ANTIC, and POKEY MUST count towards a heuristic match.'''
    assert _match(tmp_path, _rom(16 * 1024, code=code)) == FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('size, start, entry, code', (
    (16 * 1024, 0x3fff, _SEI, _STA_NMIEN * 2),        # start below cartridge space
    (16 * 1024, 0xc000, _SEI, _STA_NMIEN * 2),        # start above cartridge space
    (16 * 1024, 0x8000, 0xea, _STA_NMIEN * 2),        # implausible first instruction
    (16 * 1024, 0x8000, _SEI, _STA_NMIEN),            # a single hardware access
    (16 * 1024, 0x8000, _SEI, b'\x8d\x10\xd4' * 2),   # not an ANTIC register
    (16 * 1024, 0x8000, _SEI, b'\x8d\x20\xc0' * 2),   # not a GTIA register
    (12 * 1024, 0x8000, _SEI, _STA_NMIEN * 2),        # not a linear size
))
def test_rejected(size: int, start: int, entry: int, code: bytes, tmp_path: Path) -> None:
    '''ROMs failing any heuristic check MUST NOT be heuristic matches.'''
    data = bytearray(_rom(16 * 1024, start=start, entry=entry, code=code))[:size]
    data[-2:] = start.to_bytes(2, 'little')
    assert _match(tmp_path, bytes(data)) == FormatMatch.EXTENSION_MATCH


def test_zero_filled(tmp_path: Path) -> None:
    '''Zero-filled files MUST NOT be heuristic matches.'''
    assert _match(tmp_path, b'\0' * 16 * 1024) == FormatMatch.EXTENSION_MATCH
