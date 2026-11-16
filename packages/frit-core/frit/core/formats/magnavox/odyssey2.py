# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Magnavox Odyssey² and Philips Videopac ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'typing',
)

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

# The size of the banks that cartridges are divided into.
_BANK_SIZE: Final = 0x800

# The bank selected on reset, when both bank selection lines are high.
_RESET_BANK: Final = 3

# The number of entry points at the start of a bank, each of which
# holds a two byte instruction.
_ENTRY_POINTS: Final = 6

# The bits that all 8048 JMP opcodes share, and the mask selecting them.
# The remaining three bits are the upper bits of the target address.
_JMP_OPCODE: Final = 0x04
_JMP_MASK: Final = 0x1f

# Minimum number of entry points holding a JMP instruction needed for a
# match.
_MIN_JMP_HITS: Final = 4


def _looks_like_odyssey2(data: bytes) -> bool:
    '''Heuristically check whether data looks like an Odyssey² ROM.

       Cartridges are mapped above the BIOS of the console, starting
       at $0400. The BIOS passes control to the cartridge through six
       entry points of two bytes each at the start of that area: for
       the reset, the external interrupt, the timer interrupt, the
       vertical blanking interrupt, the start of the game, and the
       sound interrupt. Cartridges normally hold a JMP instruction in
       each one that they use, often back into a routine of the BIOS.

       This checks that at least four of the entry points of the bank
       that is selected on reset hold a JMP instruction. That bank is
       the last one of a cartridge whose size is a power of two.

       The required number of instructions was chosen by examining
       dumps of commercial cartridges, some of which leave entry
       points unused or place other instructions in them. Dumps that
       hold fewer JMP instructions there are not detected.'''
    # Banks are selected by the upper bits of the offset into the dump,
    # limited to the largest power of two that fits within it.
    start = (_RESET_BANK * _BANK_SIZE) & ((1 << (len(data).bit_length() - 1)) - 1)
    opcodes = data[start:start + 2 * _ENTRY_POINTS:2]

    return sum(map(lambda x: x & _JMP_MASK == _JMP_OPCODE, opcodes)) >= _MIN_JMP_HITS


class Odyssey2(
    FlatROM,
    name='Magnavox Odyssey² Cartridge Dump',
    id='magnavox-odyssey2',
    aliases=frozenset({
        'odyssey2',
        'philips-videopac',
        'videopac',
    }),
    file_extensions=frozenset({
        '.o2',
        '.bin',
    }),
    platform=Platform.MAGNAVOX_ODYSSEY_2,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=1024,
        maximum=16 * 1024,
        alignment=1024,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Magnavox Odyssey² and Philips Videopac format ROMs.

       These are raw dumps of the cartridge ROM with no structure that
       can be strictly recognized. Cartridges consist of up to four
       banks of 2 KiB, and those for the Videopac+ of up to 16 KiB.

       Files with a matching extension are additionally checked
       heuristically for JMP instructions in at least four of the six
       entry points at the start of the bank that is selected on reset,
       reporting FormatMatch.HEURISTIC_MATCH if the check passes. The
       number of instructions was chosen by examining dumps of
       commercial cartridges, and dumps that hold fewer of them there
       are not detected.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[Odyssey2], file: ROBinary, size: int) -> bool:
        return _looks_like_odyssey2(file.read(size))
