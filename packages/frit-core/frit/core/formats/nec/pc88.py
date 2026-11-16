# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for NEC PC-8000 / PC-8800 floppy disk images in D88 format.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._helpers.d88',
    'frit.core.formats._platform',
    'frit.core.formats.nec._n88',
    'frit.core.rom.base',
    'frit.core.rom.hash',
    'frit.core.rom.magnetic',
    'frit.core.types.frozen',
    'typing',
)

from typing import TYPE_CHECKING

from ._n88 import LAYOUT_1D, LAYOUT_2D, LAYOUT_2HD, SECTOR_SIZE, N88Image
from .._helpers.d88 import D88ROM, MEDIA_1D, MEDIA_2D, MEDIA_2HD
from .._platform import Platform
from ...rom.base import FileSizeConstraint
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.magnetic import MagneticMedia, _MagneticROMMeta
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from typing import Final

    from .._helpers.d88 import D88Disk
    from ...types.file import ROBinary


_LAYOUTS: Final = frozendict({
    MEDIA_2D: LAYOUT_2D,
    MEDIA_1D: LAYOUT_1D,
    MEDIA_2HD: LAYOUT_2HD,
})


class PC88D88(
    D88ROM,
    meta=_MagneticROMMeta,
    name='NEC PC-8000 / PC-8800 Disk Image (D88)',
    id='nec-pc-88-d88',
    aliases=frozenset({
        'pc88-d88',
    }),
    file_extensions=frozenset({
        '.d88',
    }),
    platform=Platform.NEC_PC_8000_8800,
    media_types=(MagneticMedia.FLOPPY_525,),
    file_size=FileSizeConstraint(
        minimum=0x2b0,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for PC-8000 / PC-8800 floppy disk images in D88 format.

       Files are reported as heuristic matches if a disk in them is a 2D or 1D disk, or
       holds an N88-BASIC filesystem. The filesystem is read from 2D, 1D, and 2HD disks,
       using the layout for their media type; 2DD disks are not supported.'''
    __slots__ = ()

    @classmethod
    def _open_filesystem(cls: type[PC88D88], disk: D88Disk, source: ROBinary) -> N88Image | None:
        layout = _LAYOUTS.get(disk.media)
        if layout is None:
            return None
        try:
            return N88Image(disk.stream(source, layout.sectors, SECTOR_SIZE), layout)
        except ValueError:
            return None

    @classmethod
    def _platform_match(cls: type[PC88D88], disk: D88Disk, source: ROBinary) -> bool:
        return disk.media in (MEDIA_2D, MEDIA_1D) or cls._open_filesystem(disk, source) is not None
