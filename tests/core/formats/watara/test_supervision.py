# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Supervision dumps are raw cartridge ROMs that end with the vectors of the 65C02.

   Memory map (hardware registers at $2000-$202F, banked ROM at $8000-$BFFF, and the last 16 KiB of the
   cartridge fixed at $C000-$FFFF):
   https://github.com/mamedev/mame/blob/master/src/mame/svision/svision.cpp
   https://github.com/libretro/potator/blob/master/common/memorymap.c
   https://github.com/cc65/cc65/blob/master/doc/supervision.sgml

   Location of the reset vector at $FFFC, and the opcodes of the 65C02:
   http://www.6502.org/tutorials/65c02opcodes.html

   The opcodes accepted at the reset vector and the number of register accesses are not documented properties
   of the format, so their tests are based on the implementation.

   RetroAchievements identifies cartridges by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.watara',
    'frit.core.registry',
    'frit.core.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.watara import Supervision
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_SEI: Final = 0x78
_STA_ABS: Final = 0x8d


def _build_rom(
    *,
    size: int = 0x1_0000,
    reset: int = 0xc000,
    entry: int | None = _SEI,
    accesses: int = 8,
    register: int = 0x2000,
    opcode: int = _STA_ABS,
) -> bytes:
    '''Build a synthetic dump that is mapped to end at $FFFF.

       The byte at the reset vector is set to `entry` if the vector points into the dump, and `accesses` copies
       of an instruction with the given opcode and absolute address are placed in the last 16 KiB.'''
    data = bytearray(b'\xea') * size  # NOP
    data[-0x4000 + 0x100:-0x4000 + 0x100 + 3 * accesses] = (bytes((opcode,)) + register.to_bytes(2, 'little')) * accesses
    data[-4:-2] = reset.to_bytes(2, 'little')

    if entry is not None:
        data[reset - 0x1_0000] = entry

    return bytes(data)


@pytest.mark.parametrize('size, reset', (
    (0x1_0000, 0xc000),  # start of the fixed bank of a 64 KiB cartridge
    (0x1_0000, 0xfff0),  # end of the fixed bank
    (0x2_0000, 0xc000),  # fixed bank of a larger cartridge
    (0x8000, 0x8000),  # start of a 32 KiB cartridge, which is mapped in full
    (0x8000, 0xc000),
    (0x4000, 0xc000),  # start of a 16 KiB cartridge
))
@pytest.mark.parametrize('entry', (0x78, 0xd8, 0xa2, 0xa0, 0xa9, 0x4c, 0x20, 0x64, 0x9c))
def test_heuristic(size: int, reset: int, entry: int, tmp_path: Path) -> None:
    '''Dumps that reset into their mapped part and access the hardware registers MUST be heuristic matches.'''
    path = tmp_path / 'game.sv'
    path.write_bytes(_build_rom(size=size, reset=reset, entry=entry))
    assert Supervision.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (Supervision,)
    rom = Supervision(path)
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.parametrize('opcode, register', (
    (0x8c, 0x2000),  # STY
    (0x8e, 0x2003),  # STX
    (0x9c, 0x2010),  # STZ
    (0x9d, 0x2008),  # STA abs,X
    (0x99, 0x2014),  # STA abs,Y
    (0xac, 0x2020),  # LDY
    (0xad, 0x2026),  # LDA
    (0xae, 0x2027),  # LDX
    (0x2c, 0x202f),  # BIT
))
def test_register_accesses(opcode: int, register: int, tmp_path: Path) -> None:
    '''Every kind of absolute access to a register at $2000-$202F MUST count towards a heuristic match.'''
    path = tmp_path / 'game.sv'
    path.write_bytes(_build_rom(opcode=opcode, register=register))
    assert Supervision.file_match(path) == FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('size, reset, entry, accesses, register, opcode', (
    (0x1_0000, 0xbfff, None, 8, 0x2000, _STA_ABS),  # reset vector in the banked part of a 64 KiB cartridge
    (0x8000, 0x7fff, None, 8, 0x2000, _STA_ABS),  # reset vector below a 32 KiB cartridge
    (0x4000, 0xbfff, None, 8, 0x2000, _STA_ABS),  # reset vector below a 16 KiB cartridge
    (0x1_0000, 0x0000, None, 8, 0x2000, _STA_ABS),  # reset vector in RAM
    (0x1_0000, 0xc000, 0x00, 8, 0x2000, _STA_ABS),  # BRK as the first instruction
    (0x1_0000, 0xc000, 0xea, 8, 0x2000, _STA_ABS),  # NOP as the first instruction
    (0x1_0000, 0xc000, _SEI, 7, 0x2000, _STA_ABS),  # too few register accesses
    (0x1_0000, 0xc000, _SEI, 0, 0x2000, _STA_ABS),  # no register accesses
    (0x1_0000, 0xc000, _SEI, 8, 0x2030, _STA_ABS),  # accesses above the registers
    (0x1_0000, 0xc000, _SEI, 8, 0x4000, _STA_ABS),  # accesses to video RAM
    (0x1_0000, 0xc000, _SEI, 8, 0x2000, 0x4c),  # JMP instead of an access
))
def test_heuristic_rejected(size: int, reset: int, entry: int | None, accesses: int, register: int, opcode: int, tmp_path: Path) -> None:
    '''Dumps failing any heuristic check MUST only match by extension.'''
    path = tmp_path / 'game.sv'
    path.write_bytes(_build_rom(size=size, reset=reset, entry=entry, accesses=accesses, register=register, opcode=opcode))
    assert Supervision.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert isinstance(Supervision(path), Supervision)


@pytest.mark.parametrize('size, expected', (
    (0xfff, False),
    (0x1000, True),
    (0x8000, True),
    (0x1_0000, True),
    (0x8_0000, True),
    (0x8_0001, False),
))
def test_size_limits(size: int, expected: bool) -> None:
    '''Dumps MUST be between 4 KiB and 512 KiB in size.'''
    assert (size in Supervision.META.file_size) is expected
