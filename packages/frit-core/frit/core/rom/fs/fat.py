# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only FAT12 and FAT16 filesystems.

   FATImage accepts a seekable binary stream holding a single volume, without taking
   ownership of it. The geometry is read from the BIOS parameter block of the boot
   sector. Volumes whose boot sector holds no valid BIOS parameter block, as written
   by some early MSX-DOS and PC DOS versions, may instead be read using the standard
   geometry for the media descriptor found in the first byte of the FAT, when
   `media_fallback` is set. MEDIA_GEOMETRY holds the standard geometries of these
   formats, and others, such as PC98_2HD_GEOMETRY, may be given as `geometries`.

   Names are short (8.3) names decoded as Latin-1, so that every byte is preserved,
   with an empty extension and its period removed. Long file name entries, the volume
   label entry, and the `.` and `..` entries are skipped. Directory scanning stops at
   the first entry that was never used. Children are case-sensitive, and only the
   first of several entries with the same name is exposed.

   FAT32 and exFAT volumes are not supported. Malformed structures raise ValueError
   when they are visited, including cluster chains that loop, leave the volume, or
   are shorter than the size of their file.'''

from typing import TYPE_CHECKING

from ._filesystem import _Children, _Directory, _DirectoryReader, _Extent, _FilesystemFile, _Stream
from ..base import ROMFSDir, ROMFSFile, ROMFSImage
lazy from ._timestamps import fat_timestamps
lazy from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import ClassVar, Final, Self

    from ...types.file import ROBinary

_ENTRY_SIZE: Final = 0x20
_MAX_FAT12_CLUSTERS: Final = 4084
_MAX_FAT16_CLUSTERS: Final = 65524

_ATTR_VOLUME: Final = 0x08
_ATTR_DIRECTORY: Final = 0x10
_ATTR_LONG_NAME: Final = 0x0f

type FATGeometry = tuple[int, int, int, int, int]

# Standard geometry for each media descriptor of disks without a BIOS parameter block:
# (bytes per sector, sectors per cluster, sectors per FAT, root directory entries,
# total sectors), with one reserved sector and two FATs.
MEDIA_GEOMETRY: Final[frozendict[int, FATGeometry]] = frozendict({
    0xf8: (0x200, 2, 2, 112, 720),
    0xf9: (0x200, 2, 3, 112, 1440),
    0xfa: (0x200, 2, 1, 112, 640),
    0xfb: (0x200, 2, 2, 112, 1280),
    0xfc: (0x200, 1, 2, 64, 360),
    0xfd: (0x200, 2, 2, 112, 720),
    0xfe: (0x200, 1, 1, 64, 320),
    0xff: (0x200, 2, 1, 112, 640),
})

# Geometry of 1.2 MiB 2HD disks with 1024-byte sectors, as used by the NEC PC-98 and
# Fujitsu FM Towns, which share media descriptor FE with 160 KiB 5.25-inch disks.
PC98_2HD_GEOMETRY: Final[frozendict[int, FATGeometry]] = frozendict({
    0xfe: (0x400, 1, 2, 192, 1232),
})


class FATFile(_FilesystemFile['FATImage']):
    '''A file in a FAT filesystem.'''
    __slots__ = ('_attributes',)

    FORMAT: ClassVar[str] = 'FAT'

    def __init__(self: Self, image: FATImage, extents: tuple[_Extent, ...], name: str, attributes: int) -> None:
        super().__init__(image._source, image, extents, name)
        self._attributes = attributes
        self._stat_metadata['attributes'] = attributes

    @property
    def attributes(self: Self) -> int:
        '''The attribute byte of the directory entry.'''
        return self._attributes


class FATDirectory(_Directory['FATImage']):
    '''A subdirectory whose entries are read only when requested.'''
    __slots__ = ()

    def __init__(self: Self, image: FATImage, cluster: int, name: str, ancestors: frozenset[int]) -> None:
        super().__init__(image, image._entries(image._chain_extents(cluster), ancestors), name)


class FATImage(_Stream, ROMFSImage):
    '''A FAT12 or FAT16 filesystem over a read-only seekable binary stream.

       Raises ValueError if the stream does not hold a supported volume.'''
    __slots__ = (
        '_sector_size', '_cluster_size', '_fat_offset', '_fat_size', '_root_offset', '_root_entries', '_data_offset',
        '_clusters', '_fat_bits', '_media', '_oem', '_fat', '_children_map', '_has_bpb',
    )

    FORMAT: ClassVar[str] = 'FAT'

    def __init__(self: Self, source: ROBinary, *, media_fallback: bool = False,
                 geometries: Mapping[int, FATGeometry] = MEDIA_GEOMETRY,
                 require_x86_jump: bool = True) -> None:
        size = file_size(source)
        super().__init__(source, (_Extent(start=0, size=size),), '')
        if size < 0x200:
            raise ValueError('Image too small for a FAT volume')
        boot = self._at(0, 0x200)
        geometry = self._bpb(boot, require_x86_jump=require_x86_jump)
        self._has_bpb = geometry is not None
        if geometry is None:
            geometry = self._fallback(size, geometries) if media_fallback else None
            if geometry is None:
                raise ValueError('No valid FAT BIOS parameter block')
        sector, per_cluster, reserved, fats, root, total, self._media, per_fat = geometry
        if total * sector > size:
            raise ValueError('FAT volume larger than image')
        self._oem = boot[3:0xb].decode('latin-1').rstrip(' \0') if self._has_bpb else ''
        self._sector_size = sector
        self._cluster_size = sector * per_cluster
        self._fat_offset = reserved * sector
        self._fat_size = per_fat * sector
        self._root_offset = self._fat_offset + fats * self._fat_size
        self._root_entries = root
        self._data_offset = self._root_offset + -(-root * _ENTRY_SIZE // sector) * sector
        if self._data_offset >= total * sector:
            raise ValueError('FAT volume has no data area')
        self._clusters = (total * sector - self._data_offset) // self._cluster_size
        if self._clusters > _MAX_FAT16_CLUSTERS:
            raise ValueError('FAT32 volumes are not supported')
        self._fat_bits = 12 if self._clusters <= _MAX_FAT12_CLUSTERS else 16
        self._fat: bytes | None = None
        root_extent = _Extent(start=self._root_offset, size=root * _ENTRY_SIZE)
        self._name = self._label(boot)
        self._children_map = _Children(self._entries((root_extent,), frozenset({0})))

    @staticmethod
    def _bpb(boot: bytes, *, require_x86_jump: bool = True) -> tuple[int, int, int, int, int, int, int, int] | None:
        '''Decode the BIOS parameter block, returning None if it is not valid.'''
        sector = int.from_bytes(boot[0xb:0xd], 'little')
        per_cluster, reserved, fats = boot[0xd], int.from_bytes(boot[0xe:0x10], 'little'), boot[0x10]
        root = int.from_bytes(boot[0x11:0x13], 'little')
        total = int.from_bytes(boot[0x13:0x15], 'little') or int.from_bytes(boot[0x20:0x24], 'little')
        media, per_fat = boot[0x15], int.from_bytes(boot[0x16:0x18], 'little')
        valid_boot = (0xe9, 0xeb) if require_x86_jump else (0x00, 0x60, 0xe9, 0xeb)
        if (
            boot[0] not in valid_boot or sector not in (0x80, 0x100, 0x200, 0x400, 0x800, 0x1000)
            or per_cluster not in (1, 2, 4, 8, 16, 32, 64, 128) or not reserved or not 1 <= fats <= 4 or not root
            or not total or media < 0xf0 or not per_fat
        ):
            return None
        return sector, per_cluster, reserved, fats, root, total, media, per_fat

    def _fallback(self: Self, size: int, geometries: Mapping[int, FATGeometry]) -> tuple[int, int, int, int, int, int, int, int] | None:
        '''Find the geometry for the media descriptor at the start of the FAT, which follows the single reserved sector.'''
        for media, (sector, per_cluster, per_fat, root, total) in geometries.items():
            if size >= sector + 3 and self._at(sector, 3) == bytes((media, 0xff, 0xff)):
                return sector, per_cluster, 1, 2, root, total, media, per_fat
        return None

    def _label(self: Self, boot: bytes) -> str:
        for offset in range(self._root_offset, self._root_offset + self._root_entries * _ENTRY_SIZE, _ENTRY_SIZE):
            entry = self._at(offset, _ENTRY_SIZE)
            if not entry[0]:
                break
            if entry[0] != 0xe5 and entry[0xb] & (_ATTR_VOLUME | _ATTR_DIRECTORY) == _ATTR_VOLUME \
                    and entry[0xb] != _ATTR_LONG_NAME:
                return entry[:0xb].decode('latin-1').rstrip(' ')
        if self._has_bpb and boot[0x26] == 0x29:
            return boot[0x2b:0x36].decode('latin-1').rstrip(' ')
        return ''

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @property
    def fat_bits(self: Self) -> int:
        '''The width of FAT entries: 12 or 16.'''
        return self._fat_bits

    @property
    def media(self: Self) -> int:
        '''The media descriptor byte.'''
        return self._media

    @property
    def oem_name(self: Self) -> str:
        '''The OEM name from the boot sector, or an empty string for volumes without a BIOS parameter block.'''
        return self._oem

    @property
    def has_bpb(self: Self) -> bool:
        '''Whether the geometry was read from a BIOS parameter block rather than the media descriptor.'''
        return self._has_bpb

    @property
    def clusters(self: Self) -> int:
        '''The number of data clusters.'''
        return self._clusters

    def _next(self: Self, cluster: int) -> int:
        with self._source_lock:
            if self._fat is None:
                self._fat = self._at(self._fat_offset, self._fat_size)
            fat = self._fat
        if self._fat_bits == 12:
            offset = cluster * 3 // 2
            value = int.from_bytes(fat[offset:offset + 2], 'little')
            return value >> 4 if cluster & 1 else value & 0xfff
        return int.from_bytes(fat[cluster * 2:cluster * 2 + 2], 'little')

    def _chain(self: Self, cluster: int) -> list[int]:
        end = 0xff8 if self._fat_bits == 12 else 0xfff8
        chain: list[int] = []
        seen: set[int] = set()
        while cluster < end:
            if not 2 <= cluster < self._clusters + 2:
                raise ValueError('FAT cluster outside volume')
            if cluster in seen:
                raise ValueError('FAT cluster chain loops')
            seen.add(cluster)
            chain.append(cluster)
            cluster = self._next(cluster)
        return chain

    def _chain_extents(self: Self, cluster: int, size: int | None = None) -> tuple[_Extent, ...]:
        '''Build the extents of a cluster chain, truncated to `size` bytes if given.'''
        chain = self._chain(cluster) if cluster else []
        if size is None:
            size = len(chain) * self._cluster_size
        elif size > len(chain) * self._cluster_size:
            raise ValueError('FAT cluster chain shorter than file')
        extents: list[_Extent] = []
        remaining = size
        for number in chain:
            if not remaining:
                break
            count = min(remaining, self._cluster_size)
            start = self._data_offset + (number - 2) * self._cluster_size
            if extents and extents[-1].start is not None and extents[-1].start + extents[-1].size == start:
                extents[-1] = _Extent(start=extents[-1].start, size=extents[-1].size + count)
            else:
                extents.append(_Extent(start=start, size=count))
            remaining -= count
        return tuple(extents)

    def _entries(self: Self, extents: tuple[_Extent, ...], ancestors: frozenset[int]) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        stream = _DirectoryReader(_Stream(self._source, extents, ''))
        while stream.tell() + _ENTRY_SIZE <= stream.size:
            entry = stream.read(_ENTRY_SIZE)
            if not entry[0]:
                return
            attributes = entry[0xb]
            if entry[0] == 0xe5 or attributes == _ATTR_LONG_NAME or attributes & _ATTR_VOLUME or entry[0] == 0x2e:
                continue
            raw = (b'\xe5' if entry[0] == 0x05 else entry[:1]) + entry[1:0xb]
            stem, extension = raw[:8].decode('latin-1').rstrip(' '), raw[8:].decode('latin-1').rstrip(' ')
            name = f'{stem}.{extension}' if extension else stem
            cluster = int.from_bytes(entry[0x1a:0x1c], 'little')
            if attributes & _ATTR_DIRECTORY:
                if cluster in ancestors:
                    raise ValueError('FAT directory refers to itself or an ancestor')
                child = FATDirectory(self, cluster, name, ancestors | {cluster})
                child._stat_metadata.update(attributes=attributes)
                child._stat_metadata.update(fat_timestamps(entry))
                yield name, child
            else:
                file = FATFile(self, self._chain_extents(cluster, int.from_bytes(entry[0x1c:0x20], 'little')), name, attributes)
                file._stat_metadata.update(fat_timestamps(entry))
                yield name, file
