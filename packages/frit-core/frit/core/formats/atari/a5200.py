# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Atari 5200 ROMs.'''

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
from ...rom.hash import LibRetroCRC, RANotSupported

if TYPE_CHECKING:
    from typing import Final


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
    platform='Atari 5200',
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
       but this is not a hard requirement.'''
    __slots__ = ()
