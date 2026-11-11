# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Channel F dumps are raw cartridge ROMs that the BIOS checks for a single marker byte.

   Mapping of the cartridge at $0800 after the BIOS, and the check of the BIOS for $55 in its first byte before
   it passes control to $0802:
   https://channelf.se/veswiki/index.php?title=Main_Page
   https://github.com/mamedev/mame/blob/master/src/mame/fairchild/channelf.cpp

   Encoding of the F8 PI ($28) and JMP ($29) instructions, which are followed by a big-endian address:
   https://channelf.se/veswiki/index.php?title=Opcode

   The number of call and jump instructions and the range of their targets are not documented properties of the
   format, so their tests are based on the implementation.

   RetroAchievements identifies cartridges by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.fairchild',
    'frit.core.registry',
    'frit.core.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.fairchild import ChannelF
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def _build_rom(*, marker: int = 0x55, calls: int = 16, target: int = 0x0900, opcode: int = 0x28, size: int = 0x800) -> bytes:
    '''Build a synthetic dump with `calls` copies of an instruction with the given opcode and target.'''
    data = bytearray(b'\x2b') * size  # NOP
    data[0] = marker
    data[2:2 + 3 * calls] = (bytes((opcode,)) + target.to_bytes(2, 'big')) * calls

    return bytes(data)


@pytest.mark.parametrize('ext', ('.chf', '.bin'))
@pytest.mark.parametrize('opcode, target', (
    (0x28, 0x00d0),  # PI to a routine of the BIOS
    (0x28, 0x0900),  # PI to a routine of the cartridge
    (0x29, 0x0802),  # JMP to the start of the cartridge
    (0x29, 0x1fff),  # JMP to the highest target that is counted
))
def test_heuristic(ext: str, opcode: int, target: int, tmp_path: Path) -> None:
    '''Dumps starting with the marker byte that call or jump within the BIOS and cartridge MUST be heuristic matches.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(opcode=opcode, target=target))
    assert ChannelF.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (ChannelF,)
    rom = ChannelF(path)
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.parametrize('marker, calls, target, opcode', (
    (0x54, 16, 0x0900, 0x28),  # wrong marker byte
    (0x00, 16, 0x0900, 0x28),  # no marker byte
    (0x55, 15, 0x0900, 0x28),  # too few instructions
    (0x55, 0, 0x0900, 0x28),  # no instructions
    (0x55, 16, 0x2000, 0x28),  # targets above the counted range
    (0x55, 16, 0x0900, 0x2a),  # DCI, which loads an address instead of calling it
))
def test_heuristic_rejected(marker: int, calls: int, target: int, opcode: int, tmp_path: Path) -> None:
    '''Dumps failing any heuristic check MUST only match by extension.'''
    path = tmp_path / 'game.chf'
    path.write_bytes(_build_rom(marker=marker, calls=calls, target=target, opcode=opcode))
    assert ChannelF.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert isinstance(ChannelF(path), ChannelF)


@pytest.mark.parametrize('size, expected', (
    (0x3ff, False),
    (0x400, True),
    (0x800, True),
    (0x1800, True),
    (0xf800, True),
    (0xf801, False),
))
def test_size_limits(size: int, expected: bool) -> None:
    '''Dumps MUST be at least 1 KiB and fit between $0800 and the end of the address space.'''
    assert (size in ChannelF.META.file_size) is expected
