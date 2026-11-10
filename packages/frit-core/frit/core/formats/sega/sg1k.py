# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Sega SG-1000 ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'typing',
)

from typing import TYPE_CHECKING

from ...rom.base import FileSizeConstraint
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5

if TYPE_CHECKING:
    from typing import Final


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
    platform='Sega SG-1000 / SC-3000',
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
       but this is not a hard requirement.'''
    __slots__ = ()
