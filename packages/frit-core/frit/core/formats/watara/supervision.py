# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Watara Supervision ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._helpers.mos6502',
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    're',
    'typing',
)

import re

from typing import TYPE_CHECKING

from .._helpers.mos6502 import ENTRY_OPCODES, has_matches, read_vector
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

# The size of the address space of the 65C02.
_ADDRESS_SPACE: Final = 0x1_0000

# The size of the cartridge address space ($8000-$FFFF).
_CARTRIDGE_SPACE: Final = 0x8000

# The size of the part of a larger cartridge that is always mapped at
# the end of the address space ($C000-$FFFF), which is its last 16 KiB.
_FIXED_BANK_SIZE: Final = 0x4000

# The offset of the reset vector from the end of the cartridge.
_RESET_VECTOR_OFFSET: Final = 4

# Opcodes plausible as the first instruction at the reset vector, which
# in addition to those of the 6502 include two 65C02 opcodes: STZ zero
# page and STZ absolute.
_ENTRY_OPCODES: Final = ENTRY_OPCODES | {0x64, 0x9c}

# Accesses with absolute addressing (STY, STA, STX, STZ, STA abs,X,
# STA abs,Y, LDY, LDA, LDX, and BIT) to the registers of the video,
# sound, and system hardware ($2000-$202F).
_HARDWARE_ACCESS: Final = re.compile(rb'[\x8c\x8d\x8e\x9c\x9d\x99\xac\xad\xae\x2c][\x00-\x2f]\x20')

# Minimum number of hardware register accesses needed for a match.
_MIN_HARDWARE_HITS: Final = 8


def _looks_like_supervision(data: bytes) -> bool:
    '''Heuristically check whether data looks like a Supervision ROM.

       Cartridges are mapped at the end of the address space, so they
       end with the vectors of the 65C02. Cartridges of up to 32 KiB
       are mapped in full, and only the last 16 KiB of larger ones are
       mapped on reset. This checks that the reset vector points into
       that part of the cartridge and at a plausible first instruction,
       and that the code accesses the hardware registers of the
       console.

       The opcodes and the required number of register accesses were
       chosen by examining dumps of commercial cartridges. They are
       not documented properties of the format.'''
    size = len(data)
    mapped = size if size <= _CARTRIDGE_SPACE else _FIXED_BANK_SIZE
    start = read_vector(data, _RESET_VECTOR_OFFSET)

    if start < _ADDRESS_SPACE - mapped:
        return False

    if data[start - _ADDRESS_SPACE] not in _ENTRY_OPCODES:
        return False

    return has_matches(_HARDWARE_ACCESS, data, _MIN_HARDWARE_HITS)


class Supervision(
    FlatROM,
    name='Watara Supervision Cartridge Dump',
    id='watara-supervision',
    aliases=frozenset({
        'supervision',
        'sv',
    }),
    file_extensions=frozenset({
        '.sv',
    }),
    platform=Platform.WATARA_SUPERVISION,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=4 * 1024,
        maximum=512 * 1024,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Watara Supervision format ROMs.

       Supervision ROMs are functionally just raw code dumps with
       little to no recognizable structure.

       Most ROMs are 32 or 64 KiB in size, but this is not a hard
       requirement.

       Files with a matching extension are additionally checked
       heuristically for a reset vector that points at a plausible
       first instruction within the part of the cartridge that is
       mapped on reset, and for accesses to the hardware registers of
       the console, reporting FormatMatch.HEURISTIC_MATCH if the check
       passes. The opcodes and limits used by that check were chosen by
       examining dumps of commercial cartridges.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[Supervision], file: ROBinary, size: int) -> bool:
        return _looks_like_supervision(file.read(size))
