# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Sega SG-1000 ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.formats.sega._heuristics',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'typing',
)

from typing import TYPE_CHECKING

from ._heuristics import SCAN_SIZE, count_sms_traits, looks_like_sega_z80
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary


class SG1000(
    FlatROM,
    name='Sega SG-1000 / SC-3000 cartridge dump',
    id='sega-sg-1000',
    aliases=frozenset({
        'sega-sc-3000',
        'sega-sg1k',
        'sega-sc3k',
        'sg-1000',
        'sc-3000',
        'sg1k',
        'sc3k',
    }),
    file_extensions=frozenset({
        '.sg',
        '.sgd',
        '.bin',
    }),
    platform=Platform.SEGA_SG_1000,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=8 * 1024,
        maximum=512 * 1024,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Sega SG-1000 format ROMs.

       Sega SG-1000 ROMs are functionally just raw code dumps with little
       to no recognizable structure.

       Most ROMs will be an exact power of two multiple of 1024 bytes,
       but this is not a hard requirement.

       Files with a matching extension are additionally checked
       heuristically for dumps of up to 48 KiB, reporting
       FormatMatch.HEURISTIC_MATCH if the check passes. The check
       requires a plausible first instruction and accesses to the VDP
       ports, and rejects dumps with any trait of a Master System
       program, since the Master System runs the same kind of code.

       The opcodes, patterns, and limits used by that check were chosen
       by examining dumps of commercial cartridges instead of being
       documented properties of the format. Dumps that reach the VDP
       in unusual ways, larger dumps, and dumps that by chance show a
       trait of a Master System program are not detected, and early
       Master System programs that show none of those traits may be
       detected as this format.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[SG1000], file: ROBinary, size: int) -> bool:
        if size > SCAN_SIZE:
            return False

        data = file.read(size)

        return looks_like_sega_z80(data) and count_sms_traits(data) == 0
