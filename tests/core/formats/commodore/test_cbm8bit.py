# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for formats shared by the Commodore 8-bit computers.

   Synthetic PRG files follow the VICE file formats specification: a 2-byte
   little-endian load address followed by the program data.'''

import struct

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats._platform import Platform
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.formats.commodore.cbm8bit import CBMProgram

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('load, kind', (
    (0x0801, 'BASIC (C64)'),
    (0x1001, 'BASIC (Plus/4, C16, or unexpanded VIC-20)'),
    (0x1c01, 'BASIC (C128)'),
))
def test_prg_basic(load: int, kind: str, tmp_path: Path) -> None:
    '''PRG files loading at the start of BASIC memory MUST match heuristically and report their load address.'''
    data = load.to_bytes(2, 'little') + bytes((0x0b, 0x08, 0x0a, 0x00, 0x9e, 0x32, 0x30, 0x36, 0x31, 0, 0, 0))
    path = tmp_path / 'game.prg'
    path.write_bytes(data)

    assert CBMProgram.file_match(path) == FormatMatch.HEURISTIC_MATCH
    rom = CBMProgram(path)
    header = rom.headers['Program Header']
    assert header['Load Address'].value == load
    assert header['Program Type'].value == kind
    assert rom.META.platform == Platform.COMMODORE_8BIT
    check_ids(rom, data, ra_data=data)


def test_prg_machine_code(tmp_path: Path) -> None:
    '''PRG files loading elsewhere MUST only match by extension.'''
    path = tmp_path / 'code.prg'
    path.write_bytes(b'\x00\xc0' + bytes(0x100))
    assert CBMProgram.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert CBMProgram(path).headers['Program Header']['Program Type'].value == 'Machine code or data'


def test_prg_fills_memory(tmp_path: Path) -> None:
    '''Programs that end exactly at the top of the address space MUST match.'''
    path = tmp_path / 'top.prg'
    path.write_bytes(b'\x00\xff' + bytes(0x100))
    assert CBMProgram.file_match(path) == FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize('name, data, ignore, expected', (
    ('game.bin', b'\x01\x08' + bytes(16), False, FormatMatch.NO_MATCH),
    ('game.prg', b'\x01\x08' + bytes(16), True, FormatMatch.NO_MATCH),
    ('game.prg', b'\x01\x08', False, FormatMatch.INVALID),
    ('game.prg', b'\x01\xff' + bytes(0x100), False, FormatMatch.BAD_STRUCTURE),
))
def test_prg_rejected(name: str, data: bytes, ignore: bool, expected: FormatMatch, tmp_path: Path) -> None:
    '''PRG files MUST NOT match without the extension, when too short, or when overrunning the address space.'''
    path = tmp_path / name
    path.write_bytes(data)
    assert CBMProgram.file_match(path, ignore_extensions=ignore) == expected


def test_prg_detection_shares_extension(tmp_path: Path) -> None:
    '''Registry detection MUST prefer the Commodore PRG format for BASIC programs and the GEMDOS format for its header.'''
    basic = tmp_path / 'basic.prg'
    basic.write_bytes(b'\x01\x08' + bytes(16))
    assert FORMAT_REGISTRY.detect_format(basic)[0] == (CBMProgram, FormatMatch.HEURISTIC_MATCH)

    gemdos = tmp_path / 'gemdos.prg'
    gemdos.write_bytes(struct.pack('>HIIIIIIH', 0x601a, 4, 0, 0, 0, 0, 0, 0) + bytes(4))
    assert FORMAT_REGISTRY.detect_format(gemdos)[0][0].META.id == 'atari-st-gemdos'
