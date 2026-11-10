# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Atari 2600 ROMs.'''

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
       but this is not a hard requirement.'''
    __slots__ = ()
