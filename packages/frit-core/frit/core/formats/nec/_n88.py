# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only N88-BASIC (FAT8) filesystems on 5.25-inch 2D and 1D disks.

   The filesystem is read from a stream of 256-byte sectors, 16 per track, with tracks in
   logical order (cylinder × sides + head). The directory occupies sectors 1 to 12, and
   three identical copies of the FAT occupy sectors 14 to 16, of cylinder 18, on head 1 of
   double-sided disks and head 0 of single-sided ones.

   Clusters are half tracks of 8 sectors, numbered from the start of the disk. The FAT
   holds one byte per cluster: the next cluster of a file, C1 to C8 for the last cluster
   of a file with the low bits giving the number of sectors used, FE for reserved clusters,
   and FF for free ones.

   Directory entries are 16 bytes: a 6-byte name, a 3-byte extension, the attribute byte,
   and the first cluster. Entries starting with 00 have been deleted, and an entry starting
   with FF ends the directory. Names are decoded as Latin-1, so that every byte is
   preserved, with trailing spaces and an empty extension removed. There are no
   subdirectories. Only the first of several entries with the same name is exposed.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom._filesystem',
    'frit.core.rom.base',
    'typing',
)

from typing import TYPE_CHECKING

from ...rom._filesystem import _Children, _Extent, _FilesystemFile, _Stream
from ...rom.base import ROMFSImage

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import ClassVar, Final, Self

    from ...rom.base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary

SECTOR_SIZE: Final = 0x100
SECTORS: Final = 16
CLUSTER_SECTORS: Final = 8
CLUSTER_SIZE: Final = CLUSTER_SECTORS * SECTOR_SIZE
DIRECTORY_CYLINDER: Final = 18

_ENTRY_SIZE: Final = 0x10
_DIRECTORY_SECTORS: Final = 12
_FAT_SECTORS: Final = (14, 15, 16)
_RESERVED: Final = 0xfe


class N88File(_FilesystemFile['N88Image']):
    '''A file in an N88-BASIC filesystem.'''
    __slots__ = ('_attributes',)

    FORMAT: ClassVar[str] = 'N88-BASIC'

    def __init__(self: Self, image: N88Image, extents: tuple[_Extent, ...], name: str, attributes: int) -> None:
        super().__init__(image._source, image, extents, name)
        self._attributes = attributes

    @property
    def attributes(self: Self) -> int:
        '''The attribute byte of the directory entry, such as 0x80 for binary files.'''
        return self._attributes


class N88Image(_Stream, ROMFSImage):
    '''An N88-BASIC filesystem over a stream of 256-byte sectors.

       `sides` is 2 for 2D disks and 1 for 1D disks. Raises ValueError if the FAT copies
       differ, or if the clusters holding the directory are not marked as reserved.'''
    __slots__ = ('_sides', '_clusters', '_fat', '_directory', '_children_map')

    FORMAT: ClassVar[str] = 'N88-BASIC'

    def __init__(self: Self, source: ROBinary, *, sides: int) -> None:
        size = source.seek(0, 2)
        super().__init__(source, (_Extent(start=0, size=size),), '')
        self._sides = sides
        track = DIRECTORY_CYLINDER * sides + sides - 1
        self._directory = track * SECTORS * SECTOR_SIZE
        if self._directory + SECTORS * SECTOR_SIZE > size:
            raise ValueError('Image too small for an N88-BASIC directory')
        self._clusters = min(size // CLUSTER_SIZE, 0xa0)
        copies = {self._at(self._directory + (sector - 1) * SECTOR_SIZE, SECTOR_SIZE)[:self._clusters] for sector in _FAT_SECTORS}
        if len(copies) != 1:
            raise ValueError('N88-BASIC FAT copies differ')
        self._fat = copies.pop()
        if self._fat[track * 2] != _RESERVED or self._fat[track * 2 + 1] != _RESERVED:
            raise ValueError('N88-BASIC directory clusters not reserved')
        self._children_map = _Children(self._entries())

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @property
    def clusters(self: Self) -> int:
        '''The number of clusters described by the FAT.'''
        return self._clusters

    def _entries(self: Self) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        directory = self._at(self._directory, _DIRECTORY_SECTORS * SECTOR_SIZE)
        for offset in range(0, len(directory), _ENTRY_SIZE):
            entry = directory[offset:offset + _ENTRY_SIZE]
            if entry[0] == 0xff:
                return
            if not entry[0]:
                continue
            stem, extension = entry[:6].decode('latin-1').rstrip(' '), entry[6:9].decode('latin-1').rstrip(' ')
            name = f'{stem}.{extension}' if extension else stem
            yield name, N88File(self, self._chain(entry[0xa]), name, entry[9])

    def _chain(self: Self, cluster: int) -> tuple[_Extent, ...]:
        extents: list[_Extent] = []
        seen: set[int] = set()
        while True:
            if cluster >= self._clusters:
                raise ValueError('N88-BASIC cluster outside disk')
            if cluster in seen:
                raise ValueError('N88-BASIC cluster chain loops')
            seen.add(cluster)
            value = self._fat[cluster]
            size = CLUSTER_SIZE
            if 0xc1 <= value <= 0xc8:
                size = (value - 0xc0) * SECTOR_SIZE
            elif value >= self._clusters:
                raise ValueError('Invalid N88-BASIC FAT entry')
            start = cluster * CLUSTER_SIZE
            if extents and extents[-1].start is not None and extents[-1].start + extents[-1].size == start:
                extents[-1] = _Extent(start=extents[-1].start, size=extents[-1].size + size)
            else:
                extents.append(_Extent(start=start, size=size))
            if value >= 0xc1:
                return tuple(extents)
            cluster = value
