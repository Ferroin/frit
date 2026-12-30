# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.sega.sg1k

   The synthetic dumps are described in tests/core/formats/sega/z80.py.
'''

from typing import TYPE_CHECKING

import pytest

from tests.core.formats.sega import z80
from tests.upstream_ids import check_ids
lazy from frit.core.formats.sega.sg1k import SG1000
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('size', (0x2000, 0x4000, 0x8000, 0xc000))
@pytest.mark.parametrize('name', ('game.sg', 'game.sgd', 'game.bin', 'game.mv', 'game.sc', 'game.sc3', 'game.sg1'))
def test_heuristic(size: int, name: str, tmp_path: Path) -> None:
    '''Dumps of up to 48 KiB that start properly and access the VDP MUST be heuristic matches.'''
    path = tmp_path / name
    path.write_bytes(z80.build_rom(size))
    assert SG1000.file_match(path) is FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('startup', (
    z80.STARTUP,                  # DI
    z80.STARTUP[1:],              # IM 1
    z80.STARTUP[3:],              # LD SP,nn
    b'\xc3\x00\x01',              # JP nn
    b'\x18\x10',                  # JR e
    b'\x01\x00\x00',              # LD BC,nn
))
def test_heuristic_entry(startup: bytes, tmp_path: Path) -> None:
    '''Every plausible first instruction MUST allow a heuristic match.'''
    path = tmp_path / 'game.sg'
    path.write_bytes(z80.build_rom(0x4000, startup=startup))
    assert SG1000.file_match(path) is FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('code', (
    z80.VDP_CODE + z80.MAPPER_A,
    z80.VDP_CODE + z80.MEMORY_CONTROL,
    z80.VDP_CODE + z80.TMS_TABLE,
    z80.VDP_CODE + z80.STACK_DFEF,
))
def test_heuristic_tolerated(code: bytes, tmp_path: Path) -> None:
    '''Code that falls short of a trait of a Master System program MUST still be a heuristic match.'''
    path = tmp_path / 'game.sg'
    path.write_bytes(z80.build_rom(0x4000, code=code))
    assert SG1000.file_match(path) is FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('size, startup, code', (
    (0xc001, z80.STARTUP, z80.VDP_CODE),         # larger than a cartridge without paging hardware
    (0x4000, b'\x00', z80.VDP_CODE),             # implausible first instruction
    (0x4000, z80.STARTUP, z80.SHORT_VDP_CODE),   # too few VDP accesses
    (0x4000, z80.STARTUP, z80.VDP_CODE + z80.MAPPER_A + z80.MAPPER_HL),
    (0x4000, z80.STARTUP, z80.VDP_CODE + z80.MEMORY_CONTROL + z80.IO_CONTROL),
    (0x4000, z80.STARTUP, z80.VDP_CODE + z80.REGISTER_8),
    (0x4000, z80.STARTUP, z80.VDP_CODE + z80.REGISTER_10),
    (0x4000, z80.STARTUP, z80.VDP_CODE + z80.COLOR_RAM),
    (0x4000, z80.STARTUP, z80.VDP_CODE + z80.MODE_4_TABLE),
    (0x4000, z80.STARTUP, z80.VDP_CODE + z80.EXTRA_TABLE),
    (0x4000, z80.STARTUP, z80.VDP_CODE + z80.STACK_DFF0),
    (0x4000, z80.STARTUP, z80.VDP_CODE + z80.STACK_E000),
))
def test_heuristic_rejected(size: int, startup: bytes, code: bytes, tmp_path: Path) -> None:
    '''Dumps failing any heuristic check, or with any trait of a Master System program, MUST NOT be heuristic matches.'''
    path = tmp_path / 'game.sg'
    path.write_bytes(z80.build_rom(size, startup=startup, code=code))
    assert SG1000.file_match(path) is FormatMatch.EXTENSION_MATCH


def test_detected_by_content(tmp_path: Path) -> None:
    '''A dump with an extension shared with other formats MUST be detected as this format through the heuristics.'''
    path = tmp_path / 'game.bin'
    path.write_bytes(z80.build_rom(0x8000))
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (SG1000,)


def test_size_limits() -> None:
    '''Dumps MUST be between 8 KiB and 512 KiB in size.'''
    assert 0x1fff not in SG1000.META.file_size
    assert 0x2000 in SG1000.META.file_size
    assert 0x8_0000 in SG1000.META.file_size
    assert 0x8_0001 not in SG1000.META.file_size


def test_ids(tmp_path: Path) -> None:
    '''rcheevos hashes SG-1000 dumps as a whole file, and RetroArch identifies them by the CRC32 of the file.'''
    path = tmp_path / 'game.sg'
    data = z80.build_rom(0x8000)
    path.write_bytes(data)
    check_ids(SG1000(path), data, ra_data=data)
