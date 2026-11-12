# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Fairchild Channel F ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'itertools',
    're',
    'typing',
)

import re

from itertools import islice
from typing import TYPE_CHECKING

from ...rom.base import FileSizeConstraint
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

# The address at which a cartridge is mapped, which follows the BIOS.
_CARTRIDGE_BASE: Final = 0x0800

# The size of the address space of the F8.
_ADDRESS_SPACE: Final = 0x1_0000

# The size of the smallest ROM chip used by cartridges.
_MIN_ROM_SIZE: Final = 0x400

# The byte that the BIOS requires at the start of a cartridge before it
# passes control to it.
_CARTRIDGE_MARKER: Final = 0x55

# PI (call) and JMP instructions with a target below $2000, which is
# where the BIOS and the cartridges without additional hardware are
# mapped. Addresses of the F8 are big-endian.
_CALL_OR_JUMP: Final = re.compile(rb'[\x28\x29][\x00-\x1f]')

# Minimum number of such instructions needed for a match.
_MIN_CALL_OR_JUMP_HITS: Final = 16


def _looks_like_channel_f(data: bytes) -> bool:
    '''Heuristically check whether data looks like a Channel F ROM.

       Cartridges are mapped right after the BIOS of the console, at
       $0800. The BIOS only passes control to a cartridge, at $0802,
       if its first byte is 0x55. A single byte is too little to
       recognize a cartridge by, so this additionally checks that the
       data holds several F8 call and jump instructions that target
       the area in which the BIOS and the cartridge are mapped.

       The required number of instructions and the range of their
       targets were chosen by examining dumps of commercial
       cartridges. They are not documented properties of the format.'''
    return data[0] == _CARTRIDGE_MARKER and len(tuple(islice(_CALL_OR_JUMP.finditer(data), _MIN_CALL_OR_JUMP_HITS))) == _MIN_CALL_OR_JUMP_HITS


class ChannelF(
    FlatROM,
    name='Fairchild Channel F Cartridge Dump',
    id='fairchild-channel-f-raw',
    aliases=frozenset({
        'channel-f-raw',
        'channelf-raw',
        'chf-raw',
    }),
    file_extensions=frozenset({
        '.chf',
        '.bin',
    }),
    platform='Fairchild Channel F',
    file_size=FileSizeConstraint(
        minimum=_MIN_ROM_SIZE,
        maximum=_ADDRESS_SPACE - _CARTRIDGE_BASE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Fairchild Channel F format ROMs.

       These are raw dumps of the cartridge ROM, which is mapped at
       $0800 and can extend up to the end of the address space, and
       are at least 1 KiB in size. The
       only structure they have is their first byte, which the BIOS of
       the console requires to be 0x55 and which is too little to
       recognize them by.

       Files with a matching extension are additionally checked
       heuristically for that byte and for call and jump instructions
       that target the area in which the BIOS and the cartridge are
       mapped, reporting FormatMatch.HEURISTIC_MATCH if the check
       passes. The number of instructions and the range of their
       targets were chosen by examining dumps of commercial cartridges.

       Images in the Videocart image format, which also use the `.chf`
       extension but start with a `CHANNEL F` signature, are handled by
       the Videocart class.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[ChannelF], file: ROBinary, size: int) -> bool:
        return _looks_like_channel_f(file.read(size))
