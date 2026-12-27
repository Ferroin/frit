# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Hard disk images stored in CHD files.'''

from typing import TYPE_CHECKING
lazy import re

from .file import METADATA_HARD_DISK, CHDError, CHDLogicalFile

if TYPE_CHECKING:
    from typing import Self

    from .file import CHDFile


class CHDHardDisk(CHDLogicalFile):
    '''Read-only view of the disk's sectors in logical order.

       `geometry` contains cylinders, heads, sectors per track, and bytes
       per sector in that order.
    '''
    __slots__ = ('_geometry',)

    def __init__(self: Self, chd: CHDFile, *, name: str = 'CHD') -> None:
        metadata = next(chd.find_metadata(METADATA_HARD_DISK), None)
        if metadata is None:
            raise CHDError('CHD does not contain hard disk metadata')
        match = re.fullmatch(rb'CYLS:(\d+),HEADS:(\d+),SECS:(\d+),BPS:(\d+)', metadata.data.rstrip(b'\0'))
        if match is None:
            raise CHDError('Invalid CHD hard disk geometry')
        cylinders, heads, sectors, sector_bytes = map(int, match.groups())
        if (
            not all((cylinders, heads, sectors, sector_bytes))
            or chd.logical_bytes != cylinders * heads * sectors * sector_bytes
            or chd.header.hunk_bytes % sector_bytes
            or (chd.header.version >= 5 and chd.header.unit_bytes != sector_bytes)
        ):
            raise CHDError('CHD hard disk geometry does not match the image')
        self._geometry = cylinders, heads, sectors, sector_bytes
        super().__init__(chd, name=name)

    @property
    def geometry(self: Self) -> tuple[int, int, int, int]:
        return self._geometry
