# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Atari 2600 ROMs.'''

from __future__ import annotations

from ..base import RAMD5, FlatSimpleROM, FormatInfo, LibretroCRC


class Atari2600(FlatSimpleROM):
    '''Class for Atari 2600/VCS format ROMs.

       Atari 2600 ROMs are functionally just raw code dumps with little
       to no recognizable structure.

       Most ROMs will be an exact power of two multiple of 1024 bytes,
       but this is not a hard requirement.'''
    INFO = FormatInfo(
        name='Atari 2600 Cartridge Dump',
        id='a2600',
        file_extensions=frozenset({'.a26'}),
        preferred_file_extension='.a26',
        bin_valid=True,
        platform='Atari 2600',
        ra_hash=RAMD5,
        lr_crc=LibretroCRC,
    )
