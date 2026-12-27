# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DVD-ROM content stored in CHD files, as created by `chdman createdvd`.

   The logical data of such a CHD is the plain 2048-byte-sector disc image, so
   CHDDVD is simply a read-only file view of it that validates the DVD
   metadata tag and sector alignment.
'''

from typing import TYPE_CHECKING

from .file import METADATA_DVD, CHDError, CHDLogicalFile, MetadataEntry, write_chd

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import BinaryIO, Final, Self

    from .file import CHDFile
    from ....types.file import ROBinary

DVD_SECTOR_SIZE: Final = 2048
DEFAULT_DVD_HUNK_SIZE: Final = 4096
DEFAULT_DVD_CODECS: Final = ('lzma', 'zlib', 'huff', 'flac')


class CHDDVD(CHDLogicalFile):
    '''Read-only file view of a DVD image stored in a CHD.

       Raises CHDError if the CHD lacks DVD metadata or its data is not a
       whole number of sectors.'''
    __slots__ = ()

    def __init__(self: Self, chd: CHDFile, *, name: str = 'CHD') -> None:
        if next(chd.find_metadata(METADATA_DVD), None) is None:
            raise CHDError('CHD does not contain DVD metadata')
        if chd.logical_bytes % DVD_SECTOR_SIZE or chd.header.hunk_bytes % DVD_SECTOR_SIZE:
            raise CHDError('CHD DVD data is not aligned to whole sectors')
        super().__init__(chd, name=name)


def write_dvd_chd(
    output: BinaryIO,
    data: ROBinary,
    *,
    logical_bytes: int,
    hunk_bytes: int = DEFAULT_DVD_HUNK_SIZE,
    codecs: Sequence[str] = DEFAULT_DVD_CODECS,
) -> None:
    '''Write a version 5 DVD-style CHD image from a 2048-byte-sector stream.'''
    if logical_bytes <= 0 or logical_bytes % DVD_SECTOR_SIZE:
        raise ValueError('DVD data must be a positive whole number of 2048-byte sectors')
    if hunk_bytes <= 0 or hunk_bytes % DVD_SECTOR_SIZE:
        raise ValueError('DVD CHD hunk size must be a positive multiple of 2048 bytes')
    if any(tag.startswith('cd') for tag in codecs):
        raise ValueError('CD-specific codecs cannot be used for DVD CHD images')
    write_chd(
        output,
        data,
        logical_bytes=logical_bytes,
        hunk_bytes=hunk_bytes,
        unit_bytes=DVD_SECTOR_SIZE,
        codecs=codecs,
        metadata=(MetadataEntry(tag=METADATA_DVD, flags=1, data=b'\x00'),),
    )
