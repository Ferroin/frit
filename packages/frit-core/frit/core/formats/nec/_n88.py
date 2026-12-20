# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only N88-BASIC (FAT8) filesystems on 5.25-inch 2D and 1D disks and 8-inch-format 2HD disks.

   The filesystem is read from a stream of 256-byte sectors with tracks in logical order
   (cylinder × sides + head), laid out as described by an N88Layout:

   - On 2D and 1D disks (LAYOUT_2D, LAYOUT_1D), tracks have 16 sectors and clusters are
     half tracks of 8 sectors. The directory occupies sectors 1 to 12, and three identical
     copies of the FAT occupy sectors 14 to 16, of cylinder 18, on head 1 of double-sided
     disks and head 0 of single-sided ones.
   - On 2HD disks (LAYOUT_2HD), tracks have 26 sectors and each cluster is a whole track
     side. The directory occupies sectors 1 to 22, and the FAT copies sectors 24 to 26, of
     cylinder 35, head 0.

   Clusters are numbered from the start of the disk. The FAT holds one byte per cluster:
   the next cluster of a file, C1 up to C0 plus the sectors per cluster for the last
   cluster of a file with the low bits giving the number of sectors used, FE for reserved
   clusters, and FF for free ones.

   2DD disks, whose layout is not documented in the sources available, are not supported.

   Directory entries are 16 bytes: a 6-byte name, a 3-byte extension, the attribute byte,
   and the first cluster. Entries starting with 00 have been deleted, and an entry starting
   with FF ends the directory. Names are decoded as Latin-1, so that every byte is
   preserved, with trailing spaces and an empty extension removed. There are no
   subdirectories. Only the first of several entries with the same name is exposed.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .._helpers.d88 import MEDIA_1D, MEDIA_2D, MEDIA_2HD, D88Disk
from ...rom.base import ROMFSImage
from ...rom.fs._filesystem import _Children, _Extent, _FilesystemFile, _Stream
lazy from ...file.tempfile import SpooledCompressedTempFile

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import ClassVar, Final, Self

    from ...rom.base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary

SECTOR_SIZE: Final = 0x100

_ENTRY_SIZE: Final = 0x10
_RESERVED: Final = 0xfe


@dataclass(frozen=True, slots=True, kw_only=True)
class N88Layout:
    '''The layout of an N88-BASIC disk: tracks and their sectors, cluster size, and the position of the directory and FATs.

       `directory_track` is the logical track (cylinder × sides + head) holding the
       directory, in sectors 1 to `directory_sectors`, and the FAT copies, in the sectors
       listed in `fat_sectors`. `max_clusters` is the number of clusters a full disk has.'''
    sides: int
    sectors: int
    cluster_sectors: int
    directory_track: int
    directory_sectors: int
    fat_sectors: tuple[int, ...]
    max_clusters: int

    @property
    def cluster_size(self: Self) -> int:
        '''The size of a cluster in bytes.'''
        return self.cluster_sectors * SECTOR_SIZE


LAYOUT_2D: Final = N88Layout(sides=2, sectors=16, cluster_sectors=8, directory_track=37, directory_sectors=12, fat_sectors=(14, 15, 16),
                             max_clusters=0xa0)
LAYOUT_1D: Final = N88Layout(sides=1, sectors=16, cluster_sectors=8, directory_track=18, directory_sectors=12, fat_sectors=(14, 15, 16),
                             max_clusters=0x50)
LAYOUT_2HD: Final = N88Layout(sides=2, sectors=26, cluster_sectors=26, directory_track=70, directory_sectors=22,
                              fat_sectors=(24, 25, 26), max_clusters=0x9a)


class N88File(_FilesystemFile['N88Image']):
    '''A file in an N88-BASIC filesystem.'''
    __slots__ = ('_attributes',)

    FORMAT: ClassVar[str] = 'N88-BASIC'

    def __init__(self: Self, image: N88Image, extents: tuple[_Extent, ...], name: str, attributes: int) -> None:
        super().__init__(image._source, image, extents, name)
        self._attributes = attributes
        self._stat_metadata['attributes'] = attributes

    @property
    def attributes(self: Self) -> int:
        '''The attribute byte of the directory entry, such as 0x80 for binary files.'''
        return self._attributes


class N88Image(_Stream, ROMFSImage):
    '''An N88-BASIC filesystem over a stream of 256-byte sectors laid out as described by `layout`.

       Raises ValueError if the image is too small for its directory, if the FAT copies
       differ, or if the clusters holding the directory are not marked as reserved.'''
    __slots__ = ('_layout', '_clusters', '_fat', '_directory', '_children_map')

    FORMAT: ClassVar[str] = 'N88-BASIC'

    def __init__(self: Self, source: ROBinary, layout: N88Layout) -> None:
        size = source.seek(0, 2)
        super().__init__(source, (_Extent(start=0, size=size),), '')
        self._layout = layout
        track_size = layout.sectors * SECTOR_SIZE
        self._directory = layout.directory_track * track_size
        if self._directory + track_size > size:
            raise ValueError('Image too small for an N88-BASIC directory')
        self._clusters = min(size // layout.cluster_size, layout.max_clusters)
        copies = {self._at(self._directory + (sector - 1) * SECTOR_SIZE, SECTOR_SIZE)[:self._clusters] for sector in layout.fat_sectors}
        if len(copies) != 1:
            raise ValueError('N88-BASIC FAT copies differ')
        self._fat = copies.pop()
        first = self._directory // layout.cluster_size
        if any(self._fat[c] != _RESERVED for c in range(first, (self._directory + track_size) // layout.cluster_size)):
            raise ValueError('N88-BASIC directory clusters not reserved')
        self._children_map = _Children(self._entries())

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @property
    def layout(self: Self) -> N88Layout:
        '''The layout of the disk.'''
        return self._layout

    @property
    def clusters(self: Self) -> int:
        '''The number of clusters described by the FAT.'''
        return self._clusters

    def _entries(self: Self) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        directory = self._at(self._directory, self._layout.directory_sectors * SECTOR_SIZE)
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
        cluster_size = self._layout.cluster_size
        last = 0xc0 + self._layout.cluster_sectors
        while True:
            if cluster >= self._clusters:
                raise ValueError('N88-BASIC cluster outside disk')
            if cluster in seen:
                raise ValueError('N88-BASIC cluster chain loops')
            seen.add(cluster)
            value = self._fat[cluster]
            size = cluster_size
            if 0xc1 <= value <= last:
                size = (value - 0xc0) * SECTOR_SIZE
            elif value >= self._clusters:
                raise ValueError('Invalid N88-BASIC FAT entry')
            start = cluster * cluster_size
            if extents and extents[-1].start is not None and extents[-1].start + extents[-1].size == start:
                extents[-1] = _Extent(start=extents[-1].start, size=extents[-1].size + size)
            else:
                extents.append(_Extent(start=start, size=size))
            if value >= 0xc1:
                return tuple(extents)
            cluster = value


_D88_LAYOUTS: Final = frozendict({MEDIA_2D: LAYOUT_2D, MEDIA_1D: LAYOUT_1D, MEDIA_2HD: LAYOUT_2HD})
_CANDIDATE_LAYOUTS: Final = (LAYOUT_2HD, LAYOUT_2D, LAYOUT_1D)


def has_n88_fat_track(sectors: Mapping[int, bytes], layout: N88Layout, total_tracks: int) -> bool:
    '''Report whether a decoded directory track holds valid, matching N88-BASIC FAT copies.'''
    total_size = total_tracks * layout.sectors * SECTOR_SIZE
    track_size = layout.sectors * SECTOR_SIZE
    dir_offset = layout.directory_track * track_size
    if dir_offset + track_size > total_size:
        return False
    clusters = min(total_size // layout.cluster_size, layout.max_clusters)
    copies: set[bytes] = set()
    for sec_id in layout.fat_sectors:
        raw = sectors.get(sec_id)
        if raw is None or len(raw) != SECTOR_SIZE:
            return False
        copies.add(raw[:clusters])
    if len(copies) != 1:
        return False
    fat = copies.pop()
    first = dir_offset // layout.cluster_size
    return all(fat[c] == _RESERVED for c in range(first, (dir_offset + track_size) // layout.cluster_size))


def open_n88_from_sectors(
    track_sectors: Mapping[tuple[int, int], Mapping[int, bytes]], tracks: int, sides: int,
) -> tuple[SpooledCompressedTempFile, N88Image] | None:
    '''Open an N88-BASIC filesystem from decoded (cylinder, side) -> {sector_id: data} sectors.'''
    total_tracks = tracks * sides
    for layout in _CANDIDATE_LAYOUTS:
        if layout.sides != sides:
            continue
        dir_cyl, dir_side = divmod(layout.directory_track, sides)
        dir_secs = track_sectors.get((dir_cyl, dir_side))
        if dir_secs is None or not has_n88_fat_track(dir_secs, layout, total_tracks):
            continue
        buf = SpooledCompressedTempFile()
        zero = bytes(SECTOR_SIZE)
        for cyl in range(tracks):
            for side in range(sides):
                secs = track_sectors.get((cyl, side))
                for sec_id in range(1, layout.sectors + 1):
                    payload = secs.get(sec_id) if secs is not None else None
                    buf.write(payload if payload is not None and len(payload) == SECTOR_SIZE else zero)
        buf.seek(0)
        try:
            return buf, N88Image(buf, layout)
        except ValueError:
            buf.close()
    return None


def open_d88_n88(disk: D88Disk, source: ROBinary) -> N88Image | None:
    '''Open an N88-BASIC filesystem using the layout for the D88 media type.'''
    layout = _D88_LAYOUTS.get(disk.media)
    if layout is None:
        return None
    try:
        return N88Image(disk.stream(source, layout.sectors, SECTOR_SIZE), layout)
    except ValueError:
        return None
