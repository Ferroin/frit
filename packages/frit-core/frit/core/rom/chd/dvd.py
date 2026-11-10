# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DVD-ROM content stored in CHD files, as created by `chdman createdvd`.

   The logical data of such a CHD is the plain 2048-byte-sector disc image, so
   CHDDVD is simply a read-only file view of it that validates the DVD
   metadata tag and sector alignment.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.chd.file',
    'typing',
)

from typing import TYPE_CHECKING

from .file import METADATA_DVD, CHDLogicalFile

if TYPE_CHECKING:
    from typing import Final, Self

    from .file import CHDFile

DVD_SECTOR_SIZE: Final = 2048


class CHDDVD(CHDLogicalFile):
    '''Read-only file view of a DVD image stored in a CHD.

       Raises ValueError if the CHD lacks DVD metadata or its data is not a
       whole number of sectors.'''
    __slots__ = ()

    def __init__(self: Self, chd: CHDFile, *, name: str = 'CHD') -> None:
        if next(chd.find_metadata(METADATA_DVD), None) is None:
            raise ValueError('CHD does not contain DVD metadata')
        if chd.logical_bytes % DVD_SECTOR_SIZE or chd.header.hunk_bytes % DVD_SECTOR_SIZE:
            raise ValueError('CHD DVD data is not aligned to whole sectors')
        super().__init__(chd, name=name)
