# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Hard disk images stored in CHD files.'''

from typing import TYPE_CHECKING
lazy import re

from .file import METADATA_HARD_DISK, CHDError, CHDLogicalFile, MetadataEntry, write_chd

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import BinaryIO, Final, Self

    from .file import CHDFile
    from ....types.file import ROBinary

HARD_DISK_SECTOR_SIZE: Final = 512
DEFAULT_HARD_DISK_HUNK_SIZE: Final = 4096
DEFAULT_HARD_DISK_CODECS: Final = ('lzma', 'zlib', 'huff', 'flac')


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


def _geometry(sectors: int) -> tuple[int, int, int]:
    '''Return the cylinders, heads, and sectors per track for a number of sectors.

       This gives the same result as chdman for sizes that chdman does not
       have to round up, and always matches the size exactly.'''
    for track_sectors in range(63, 1, -1):
        if sectors % track_sectors:
            continue
        tracks = sectors // track_sectors
        for heads in range(16, 1, -1):
            if not tracks % heads:
                return tracks // heads, heads, track_sectors
    return sectors, 1, 1


def write_hard_disk_chd(
    output: BinaryIO,
    data: ROBinary,
    *,
    logical_bytes: int,
    hunk_bytes: int = DEFAULT_HARD_DISK_HUNK_SIZE,
    codecs: Sequence[str] = DEFAULT_HARD_DISK_CODECS,
) -> None:
    '''Write a version 5 hard disk CHD image from a stream of 512-byte sectors, with a geometry derived from its size.'''
    if logical_bytes <= 0 or logical_bytes % HARD_DISK_SECTOR_SIZE:
        raise ValueError('Hard disk data must be a positive whole number of 512-byte sectors')
    if hunk_bytes <= 0 or hunk_bytes % HARD_DISK_SECTOR_SIZE:
        raise ValueError('Hard disk CHD hunk size must be a positive multiple of 512 bytes')
    if any(tag.startswith('cd') for tag in codecs):
        raise ValueError('CD-specific codecs cannot be used for hard disk CHD images')
    cylinders, heads, sectors = _geometry(logical_bytes // HARD_DISK_SECTOR_SIZE)
    geometry = f'CYLS:{cylinders},HEADS:{heads},SECS:{sectors},BPS:{HARD_DISK_SECTOR_SIZE}\0'
    write_chd(
        output,
        data,
        logical_bytes=logical_bytes,
        hunk_bytes=hunk_bytes,
        unit_bytes=HARD_DISK_SECTOR_SIZE,
        codecs=codecs,
        metadata=(MetadataEntry(tag=METADATA_HARD_DISK, flags=1, data=geometry.encode('ascii')),),
    )
