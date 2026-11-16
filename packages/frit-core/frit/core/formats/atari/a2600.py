# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Atari 2600 ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._helpers.mos6502',
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.types.frozen',
    'functools',
    're',
    'typing',
)

import re

from functools import cache
from typing import TYPE_CHECKING

from .._helpers.mos6502 import ENTRY_OPCODES, ZP_STORE, has_matches, read_vector
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

# 6502 opcodes for instructions with absolute addressing that read or
# write their operand address, and so trigger a bank switching hotspot:
# NOP (unofficial, used by some carts), BIT, STY, STA, STX, LDY, LDA,
# LDX, and CMP.
_ABS_OPCODES: Final = rb'[\x0c\x2c\x8c\x8d\x8e\xac\xad\xae\xcd]'

# High address bytes that map to $1Fxx within the 13-bit cartridge
# address space ($1F, $3F, ..., $FF).
_HOTSPOT_PAGES: Final = rb'[\x1f\x3f\x5f\x7f\x9f\xbf\xdf\xff]'

# Ranges of the low byte of the bank switching hotspots, by ROM size,
# for the commonly used banking schemes:
#
# - F8 (8 KiB, Atari): $1FF8-$1FF9
# - E0 (8 KiB, Parker Brothers): $1FE0-$1FF7
# - FA (12 KiB, CBS RAM Plus): $1FF8-$1FFA
# - F6 (16 KiB, Atari): $1FF6-$1FF9
# - E7 (16 KiB, M-Network): $1FE0-$1FEB
# - F4 (32 KiB, Atari): $1FF4-$1FFB
# - EF (64 KiB, CPUWIZ): $1FE0-$1FEF
#
# The SuperChip (SC) variants of F8, F6, and F4 use the same hotspots.
_HOTSPOT_RANGES: Final = frozendict({
    8 * 1024: rb'\xe0-\xf9',
    12 * 1024: rb'\xf8-\xfa',
    16 * 1024: rb'\xe0-\xeb\xf6-\xf9',
    32 * 1024: rb'\xf4-\xfb',
    64 * 1024: rb'\xe0-\xef',
})

# Tigervision (3F) carts switch banks by writing to $3F with a zero
# page store, which is otherwise an unused TIA register, and come in
# any multiple of 2 KiB.
_TIGERVISION: Final = ZP_STORE + rb'\x3f'

# A zero page store to WSYNC ($02), which nearly every 2600 program
# uses to synchronize with the display.
_WSYNC: Final = re.compile(ZP_STORE + rb'\x02')

# Minimum number of hotspot accesses needed to consider a ROM banked.
_MIN_HOTSPOT_HITS: Final = 2


@cache
def _bank_pattern(size: int) -> re.Pattern[bytes] | None:
    '''Return the pattern matching bank switching accesses for ROMs of the given size, if any are known.'''
    alternatives = []

    if size in _HOTSPOT_RANGES:
        alternatives.append(_ABS_OPCODES + b'[' + _HOTSPOT_RANGES[size] + b']' + _HOTSPOT_PAGES)

    if size >= 8 * 1024 and size % (2 * 1024) == 0:
        alternatives.append(_TIGERVISION)

    return re.compile(b'|'.join(alternatives)) if alternatives else None


def _looks_like_2600(data: bytes) -> bool:
    '''Heuristically check whether data looks like an Atari 2600 ROM.

       This checks that the reset vector points into the cartridge
       address space and that the code writes to WSYNC. Unbanked 2
       and 4 KiB ROMs must also have a plausible instruction at the
       reset vector, and larger ROMs must access the bank switching
       hotspots of a common banking scheme for their size.'''
    size = len(data)

    if size < 2 * 1024:
        return False

    # The reset vector is at $FFFC, which is the last 4 bytes of the
    # bank that is visible at power on, and must point into the
    # cartridge address space ($1000-$1FFF and its mirrors).
    vector = read_vector(data, 4)

    if not vector & 0x1000:
        return False

    if _WSYNC.search(data) is None:
        return False

    if size in (2 * 1024, 4 * 1024):
        return data[vector & (size - 1)] in ENTRY_OPCODES

    pattern = _bank_pattern(size)

    return pattern is not None and has_matches(pattern, data, _MIN_HOTSPOT_HITS)


class Atari2600(
    FlatROM,
    name='Atari 2600 Cartridge Dump',
    id='atari-2600',
    aliases=frozenset({
        'a2600',
        'atari-vcs',
    }),
    file_extensions=frozenset({
        '.a26',
        '.bin',
    }),
    platform=Platform.ATARI_2600,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=1024,
        maximum=64 * 1024,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari 2600/VCS format ROMs.

       Atari 2600 ROMs are functionally just raw code dumps with little
       to no recognizable structure.

       Most ROMs will be an exact power of two multiple of 1024 bytes,
       but this is not a hard requirement.

       Files with a matching extension are additionally checked
       heuristically for unbanked 2 and 4 KiB ROMs and for the commonly
       used F8, E0, FA, F6, E7, F4, EF, and 3F banking schemes (along
       with the SuperChip variants of these), reporting
       FormatMatch.HEURISTIC_MATCH if the check passes.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[Atari2600], file: ROBinary, size: int) -> bool:
        return _looks_like_2600(file.read(size))
