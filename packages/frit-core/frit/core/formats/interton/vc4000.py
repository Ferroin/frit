# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Raw cartridge dumps for Interton VC 4000.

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

# S2650 absolute loads and stores directed at the platform's video area.
# The high address bits may also encode addressing modes; this simple
# heuristic counts only direct accesses without those bits set.
_VIDEO_ACCESS: Final = re.compile(rb'[\x0c-\x0f\xcc-\xcf][\x17\x1f].', re.DOTALL)


class VC4000(
    FlatROM,
    name='Interton VC 4000 Cartridge Dump',
    id='interton-vc4000',
    aliases=frozenset(('vc4000', 'vc4k')),
    file_extensions=frozenset(('.bin',)),
    platform=Platform.INTERTON_VC_4000,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(minimum=2048, maximum=6144),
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
    def _heuristic_match(cls: type[VC4000], file: ROBinary, size: int) -> bool:
        data = file.read(size)
        # Common S2650 startup instructions: EORZ, BCTA, PPSU, LODI,
        # NOP, and BSTA. This excludes unrelated CPU instruction streams.
        return data[0] in {0x20, 0x1f, 0x76, 0x04, 0xc0, 0x3f} and len(tuple(_VIDEO_ACCESS.finditer(data))) >= 32
