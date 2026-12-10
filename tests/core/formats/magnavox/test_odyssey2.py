# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Odyssey² dumps are raw banks of 2 KiB that the BIOS enters through six entry points.

   Mapping of the cartridge at $0400, and the six entry points at its start (reset, external interrupt, timer
   interrupt, vertical blanking interrupt, start of the game, and sound interrupt):
   https://atarihq.com/danb/files/o2doc.pdf

   Selection of one of four banks of 2 KiB by the two lowest lines of port 1, which are high on reset, and the
   masking of the resulting offset by the largest power of two that fits in the dump:
   https://github.com/mamedev/mame/blob/master/src/devices/bus/odyssey2/rom.cpp

   Encoding of the 8048 JMP instruction (the upper three bits of the target, then 0b00100, then the lower eight
   bits of the target in a second byte):
   https://github.com/mamedev/mame/blob/master/src/devices/cpu/mcs48/mcs48.cpp

   The number of entry points that have to hold a JMP instruction is not a documented property of the format, so
   its tests are based on the implementation.

   RetroAchievements identifies cartridges by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from typing import TYPE_CHECKING

import pytest

lazy from frit.core.formats.magnavox import Odyssey2
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import wait_for_new_timestamp

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_BANK_SIZE: Final = 0x800

# Two byte instructions other than JMP: MOV A,# and CALL.
_NOT_JMP: Final = (b'\x23\x00', b'\x14\x00')


def _jmp(target: int) -> bytes:
    '''Encode an 8048 JMP instruction to an 11-bit address.'''
    return bytes((((target >> 8) << 5) | 0x04, target & 0xff))


def _entry_points(jumps: int) -> bytes:
    '''Build the six entry points of a bank, the first `jumps` of which hold a JMP instruction.'''
    targets = (0x4c3, 0x009, 0x71a, 0x01a, 0x200, 0x644)

    return b''.join(_jmp(targets[index]) if index < jumps else _NOT_JMP[index % 2] for index in range(6))


def _build_rom(*, size: int = _BANK_SIZE, bank_start: int | None = None, jumps: int = 6) -> bytes:
    '''Build a synthetic dump with entry points at `bank_start`, which defaults to the start of the last bank.'''
    data = bytearray(b'\x00') * size
    start = max(0, size - _BANK_SIZE) if bank_start is None else bank_start
    data[start:start + 12] = _entry_points(jumps)

    return bytes(data)


@pytest.mark.parametrize('ext', ('.o2', '.bin'))
@pytest.mark.parametrize('size', (0x400, 0x800, 0x1000, 0x2000, 0x4000))
@pytest.mark.parametrize('jumps', (4, 5, 6))
def test_heuristic(ext: str, size: int, jumps: int, tmp_path: Path) -> None:
    '''Dumps with JMP instructions in the entry points of the bank selected on reset MUST be heuristic matches.'''
    path = tmp_path / f'game{ext}'
    # The bank selected on reset is the fourth one, which wraps around within the largest power of two that
    # fits in the dump.
    path.write_bytes(_build_rom(size=size, bank_start=(3 * _BANK_SIZE) % size, jumps=jumps))
    assert Odyssey2.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (Odyssey2,)
    rom = Odyssey2(path)
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


def test_heuristic_size_not_power_of_two(tmp_path: Path) -> None:
    '''The bank selected on reset of a 12 KiB dump MUST be the fourth bank of its first 8 KiB.'''
    path = tmp_path / 'game.o2'
    path.write_bytes(_build_rom(size=0x3000, bank_start=0x1800))
    assert Odyssey2.file_match(path) == FormatMatch.HEURISTIC_MATCH
    # The cached match is only checked again once the modification time of the file changes.
    wait_for_new_timestamp(path)
    path.write_bytes(_build_rom(size=0x3000, bank_start=0x2800))
    assert Odyssey2.file_match(path) == FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize('size, bank_start, jumps', (
    (0x800, 0, 3),  # too few JMP instructions
    (0x800, 0, 0),  # no JMP instructions
    (0x1000, 0, 6),  # entry points only in the first of two banks
    (0x2000, 0x1000, 6),  # entry points only in the third of four banks
    (0x800, 1, 6),  # JMP instructions at odd offsets
))
def test_heuristic_rejected(size: int, bank_start: int, jumps: int, tmp_path: Path) -> None:
    '''Dumps failing the heuristic check MUST only match by extension.'''
    path = tmp_path / 'game.o2'
    path.write_bytes(_build_rom(size=size, bank_start=bank_start, jumps=jumps))
    assert Odyssey2.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert isinstance(Odyssey2(path), Odyssey2)


@pytest.mark.parametrize('size, expected', (
    (0x3ff, False),
    (0x400, True),
    (0x800, True),
    (0x900, False),
    (0x3000, True),
    (0x4000, True),
    (0x4400, False),
))
def test_size_limits(size: int, expected: bool) -> None:
    '''Dumps MUST be a whole number of kibibytes of at most 16 KiB.'''
    assert (size in Odyssey2.META.file_size) is expected
