# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Atari 5200 ROMs.'''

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
from ...rom.hash import LibRetroCRC, RANotSupported

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

# Accesses with absolute addressing (STY, STA, STX, STA abs,X, STA abs,Y,
# LDY, LDA, LDX, and BIT) to the registers of GTIA ($C000-$C01F),
# ANTIC ($D400-$D40F), or POKEY ($E800-$E80F), which only exist at
# these addresses on the 5200.
_HARDWARE_ACCESS: Final = re.compile(
    rb'[\x8c\x8d\x8e\x9d\x99\xac\xad\xae\x2c](?:[\x00-\x1f]\xc0|[\x00-\x0f][\xd4\xe8])'
)

# Minimum number of hardware register accesses needed for a match.
_MIN_HARDWARE_HITS: Final = 2

# Cartridge sizes that map linearly to the end of the cartridge
# address space at $BFFF.
_LINEAR_SIZES: Final = frozenset({4 * 1024, 8 * 1024, 16 * 1024, 32 * 1024})


def _looks_like_5200(data: bytes) -> bool:
    '''Heuristically check whether data looks like an Atari 5200 ROM.

       Cartridges end with a header at $BFE8-$BFFF, whose last two
       bytes are the start address of the cartridge. This checks that
       the start address is in the cartridge address space
       ($4000-$BFFF) and holds a plausible first instruction, and that
       the code accesses the registers of the 5200 custom chips.'''
    size = len(data)

    if size not in _LINEAR_SIZES:
        return False

    start = read_vector(data, 2)

    if not 0x4000 <= start <= 0xbfff:
        return False

    # Smaller cartridges are mirrored, so the low bits of the address
    # give the offset into the dump.
    if data[start & (size - 1)] not in ENTRY_OPCODES:
        return False

    return has_matches(_HARDWARE_ACCESS, data, _MIN_HARDWARE_HITS)


class Atari5200(
    FlatROM,
    name='Atari 5200 Cartridge Dump',
    id='atari-5200',
    aliases=frozenset({
        'a5200',
        'atari-supersystem',
    }),
    file_extensions=frozenset({
        '.a52',
        '.bin',
    }),
    platform=Platform.ATARI_5200,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=1024,
        maximum=1024 * 1024,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari 5200 format ROMs.

       Atari 5200 ROMs are functionally just raw code dumps with little
       to no recognizable structure.

       Most ROMs will be an exact power of two multiple of 1024 bytes,
       but this is not a hard requirement.

       Files with a matching extension are additionally checked
       heuristically for linearly mapped 4, 8, 16, and 32 KiB ROMs,
       reporting FormatMatch.HEURISTIC_MATCH if the check passes.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[Atari5200], file: ROBinary, size: int) -> bool:
        return _looks_like_5200(file.read(size))
