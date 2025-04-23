# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Atari 5200 ROMs.'''

from __future__ import annotations

from ..base import BaseROM, FormatInfo, LibretroCRC, RAUnsupported


class Atari5200(BaseROM):
    '''Class for Atari 5200 format ROMs.

       Atari 5200 ROMs are functionally just raw code dumps with little
       to no recognizable structure.

       Most ROMs will be an exact power of two multiple of 1024 bytes,
       but this is not a hard requirement.'''
    META = FormatInfo(
        name='Atari 5200 Cartridge Dump',
        id='atari-5200',
        aliases=frozenset({
            'a5200',
            'atari-supersystem',
        }),
        file_extensions=frozenset({'.a52'}),
        preferred_file_extension='.a52',
        bin_valid=True,
        platform='Atari 5200',
        ra_hash=RAUnsupported,
        lr_crc=LibretroCRC,
    )
