# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Raw cartridge dumps for Welback Mega Duck / Cougar Boy.

   Detection thresholds are empirical and are not properties of the format.
   Files failing the heuristic remain extension matches.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    're',
    'typing',
)

import re

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

# LDH loads and stores of the Mega Duck video registers ($FF10-$FF1F).
_VIDEO_ACCESS: Final = re.compile(rb'[\xe0\xf0][\x10-\x1f]')


class MegaDuck(
    FlatROM,
    name='Welback Mega Duck / Cougar Boy Cartridge Dump',
    id='welback-megaduck',
    aliases=frozenset(('welback-cougarboy', 'megaduck', 'cougarboy')),
    file_extensions=frozenset(('.bin', '.cb')),
    platform=Platform.WELBACK_MEGA_DUCK,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(minimum=16384, maximum=131072),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Raw cartridge data, identified heuristically by hardware accesses.

       No internal header is present. Only filename metadata is parsed.
       Size bounds cover the cartridge address space and observed dumps;
       alignment is not required, allowing unpadded aftermarket programs.
    '''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[MegaDuck], file: ROBinary, size: int) -> bool:
        data = file.read(min(size, 0x8000))
        # Reset begins at zero, commonly with DI followed by JP, JP alone,
        # or DI followed by LD SP. These are observations, not a signature.
        start = 1 if data[0] == 0xf3 else 0
        if data[start] == 0xc3:
            target = int.from_bytes(data[start + 1:start + 3], 'little')
            if target >= min(size, 0x8000):
                return False
        elif data[:2] != b'\xf3\x31':
            return False

        return len(tuple(_VIDEO_ACCESS.finditer(data))) >= 8
