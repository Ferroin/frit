# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Atari 2600 ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.types.format',
    'frit.core.types.frozen',
    'functools',
    'os',
    're',
    'typing',
)

import os
import re

from functools import cache
from typing import TYPE_CHECKING

from ...file import FileObjectInfo, open_file
from ...rom.base import FileSizeConstraint
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...types.format import FormatMatch
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path
    from typing import Any, Final

    from ...file.patch import Patch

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
# page store (STY, STA, or STX), which is otherwise an unused TIA
# register, and come in any multiple of 2 KiB.
_TIGERVISION: Final = rb'[\x84\x85\x86]\x3f'

# A zero page store (STY, STA, or STX) to WSYNC ($02), which nearly
# every 2600 program uses to synchronize with the display.
_WSYNC: Final = re.compile(rb'[\x84\x85\x86]\x02')

# Opcodes plausible as the first instruction at the reset vector: SEI,
# CLD, LDX #, LDY #, LDA #, JMP, and JSR.
_ENTRY_OPCODES: Final = frozenset({0x78, 0xd8, 0xa2, 0xa0, 0xa9, 0x4c, 0x20})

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
    vector = data[-4] | (data[-3] << 8)

    if not vector & 0x1000:
        return False

    if _WSYNC.search(data) is None:
        return False

    if size in (2 * 1024, 4 * 1024):
        return data[vector & (size - 1)] in _ENTRY_OPCODES

    pattern = _bank_pattern(size)

    if pattern is None:
        return False

    hits = 0

    for _ in pattern.finditer(data):
        hits += 1

        if hits >= _MIN_HOTSPOT_HITS:
            return True

    return False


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
    platform='Atari 2600',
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
    def _match_format(
        cls: type[Atari2600],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        ret = super()._match_format(
            file,
            patches=patches,
            autopatch=autopatch,
        )

        if ret not in (FormatMatch.POSSIBLE_MATCH, FormatMatch.EXTENSION_MATCH):
            return ret

        if not isinstance(file, FileObjectInfo):
            file = open_file(
                file,
                patches=patches,
                autopatch=autopatch,
            )

        cur = file.file.tell()

        try:
            file.file.seek(0, os.SEEK_SET)
            data = file.file.read()
        finally:
            file.file.seek(cur, os.SEEK_SET)

        return FormatMatch.HEURISTIC_MATCH if _looks_like_2600(data) else ret
