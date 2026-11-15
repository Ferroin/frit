# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only CP/M 2.2 and CP/M Plus filesystems in the formats used by Amstrad computers.

   The filesystem is read from a stream of sectors in logical track order, after the
   reserved tracks, as described by a CPMGeometry. The directory occupies the first blocks
   of the data area. When the disk has more than 256 blocks, each directory entry holds
   eight 16-bit block numbers instead of sixteen 8-bit ones.

   A directory entry is 32 bytes: the user number (E5 for deleted entries), an 8-byte name
   and 3-byte extension whose high bits are attribute flags (read-only, system, and archived
   on the extension bytes), the extent number low bits EX, S1, the extent number high bits
   S2, the number of 128-byte records RC in the last logical extent described by the entry,
   and the block numbers. Entries with user numbers above 15, such as disk labels and date
   stamps, are not exposed as files. CP/M Plus SFCB timestamps are read for extent
   zero entries; the directory label selects creation or access time.

   Files consist of the blocks of their entries in extent order. Their size is that of all
   logical extents before the highest one (16 KiB each) plus the records of the entry with
   the highest extent number. They are named NAME.EXT, prefixed with `N:` for user numbers
   N other than 0. AMSDOS and +3DOS headers, if present, are left in the file data.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'frit.core.rom.fs._filesystem',
    'frit.core.rom.fs._timestamps',
    'frit.core.rom.base',
    'frit.core.types.frozen',
    'typing',
)

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...rom.base import ROMFSImage
from ...rom.fs._filesystem import _Extent, _FilesystemFile, _Stream
from ...rom.fs._timestamps import cpm_timestamp
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import ClassVar, Final, Self

    from ...rom.base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary

_ENTRY_SIZE: Final = 0x20
_RECORD: Final = 0x80
_EXTENT: Final = 0x4000


@dataclass(frozen=True, slots=True, kw_only=True)
class CPMGeometry:
    '''The layout of a CP/M disk.

       `tracks` is the total number of logical tracks (over all sides), `sectors` the number
       of sectors per track, `sector_size` their size, `reserved` the number of reserved
       tracks, `block_size` the allocation block size, and `directory_blocks` the number of
       blocks holding the directory.'''
    name: str
    tracks: int
    sectors: int
    sector_size: int = 0x200
    reserved: int = 0
    block_size: int = 0x400
    directory_blocks: int = 2


class CPMFile(_FilesystemFile['CPMImage']):
    '''A file in a CP/M filesystem.'''
    __slots__ = ('_user', '_flags')

    FORMAT: ClassVar[str] = 'CP/M'

    def __init__(self: Self, image: CPMImage, extents: tuple[_Extent, ...], name: str, user: int, flags: int) -> None:
        super().__init__(image._source, image, extents, name)
        self._user = user
        self._flags = flags
        self._stat_metadata.update(user=self.user, read_only=self.read_only, system=self.system, archived=self.archived)

    @property
    def user(self: Self) -> int:
        '''The user number of the file.'''
        return self._user

    @property
    def read_only(self: Self) -> bool:
        '''Whether the read-only attribute is set.'''
        return bool(self._flags & 1)

    @property
    def system(self: Self) -> bool:
        '''Whether the system (hidden) attribute is set.'''
        return bool(self._flags & 2)

    @property
    def archived(self: Self) -> bool:
        '''Whether the archived attribute is set.'''
        return bool(self._flags & 4)


class CPMImage(_Stream, ROMFSImage):
    '''A CP/M filesystem over a stream of sectors in logical track order.

       Raises ValueError if the image is too small for its directory, or if the directory
       refers to blocks outside the disk.'''
    __slots__ = ('_geometry', '_data', '_blocks', '_wide', '_children_map')

    FORMAT: ClassVar[str] = 'CP/M'

    def __init__(self: Self, source: ROBinary, geometry: CPMGeometry, *, name: str = '') -> None:
        size = source.seek(0, 2)
        super().__init__(source, (_Extent(start=0, size=size),), name)
        self._geometry = geometry
        self._data = geometry.reserved * geometry.sectors * geometry.sector_size
        data_size = (geometry.tracks - geometry.reserved) * geometry.sectors * geometry.sector_size
        self._blocks = min(data_size, size - self._data) // geometry.block_size
        if self._blocks <= geometry.directory_blocks or self._blocks > 0x10000:
            raise ValueError('Unsupported CP/M disk size')
        self._wide = self._blocks > 0x100
        self._children_map = self._scan(self._at(self._data, geometry.directory_blocks * geometry.block_size))

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @property
    def geometry(self: Self) -> CPMGeometry:
        '''The layout of the disk.'''
        return self._geometry

    @property
    def blocks(self: Self) -> int:
        '''The number of blocks in the data area.'''
        return self._blocks

    def _pointers(self: Self, entry: bytes) -> list[int]:
        if self._wide:
            return [int.from_bytes(entry[i:i + 2], 'little') for i in range(0x10, 0x20, 2)]
        return list(entry[0x10:0x20])

    def _scan(self: Self, directory: bytes) -> frozendict[str, ROMFSDir | ROMFSFile]:
        files: dict[tuple[int, bytes], list[bytes]] = {}
        timestamps: dict[tuple[int, bytes], dict[str, object]] = {}
        label = next((directory[i:i + _ENTRY_SIZE] for i in range(0, len(directory), _ENTRY_SIZE) if directory[i] == 0x20), None)
        first_key = 'accessed' if label is not None and label[0xc] & 0x40 else 'created'
        for offset in range(0, len(directory), _ENTRY_SIZE):
            entry = directory[offset:offset + _ENTRY_SIZE]
            if entry[0] > 15:
                continue
            key = entry[0], bytes(c & 0x7f for c in entry[1:0xc])
            files.setdefault(key, []).append(entry)
            slot = offset // _ENTRY_SIZE % 4
            sfcb = directory[(offset // 0x80) * 0x80 + 0x60:(offset // 0x80 + 1) * 0x80]
            if slot < 3 and len(sfcb) == _ENTRY_SIZE and sfcb[0] == 0x21 and not entry[0xe] and not entry[0xc] & 0x1f:
                metadata: dict[str, object] = {}
                for name, start in ((first_key, 1 + slot * 10), ('modified', 5 + slot * 10)):
                    value = cpm_timestamp(sfcb[start:start + 4])
                    if value is not None:
                        metadata[name] = value
                metadata['password_mode'] = sfcb[9 + slot * 10]
                timestamps[key] = metadata
        children: dict[str, ROMFSDir | ROMFSFile] = {}
        block_size = self._geometry.block_size
        for (user, raw), entries in files.items():
            entries.sort(key=lambda e: (e[0xe] << 5) | (e[0xc] & 0x1f))
            stem, extension = raw[:8].decode('latin-1').rstrip(' '), raw[8:].decode('latin-1').rstrip(' ')
            name = f'{stem}.{extension}' if extension else stem
            if user:
                name = f'{user}:{name}'
            last = entries[-1]
            remaining = ((last[0xe] << 5) | (last[0xc] & 0x1f)) * _EXTENT + min(last[0xf], 0x80) * _RECORD
            extents: list[_Extent] = []
            for entry in entries:
                for block in self._pointers(entry):
                    if not block or not remaining:
                        continue
                    if block >= self._blocks:
                        raise ValueError('CP/M block outside disk')
                    count = min(block_size, remaining)
                    start = self._data + block * block_size
                    if extents and extents[-1].start is not None and extents[-1].start + extents[-1].size == start:
                        extents[-1] = _Extent(start=extents[-1].start, size=extents[-1].size + count)
                    else:
                        extents.append(_Extent(start=start, size=count))
                    remaining -= count
            flags = (entries[0][9] >> 7) | ((entries[0][10] >> 7) << 1) | ((entries[0][11] >> 7) << 2)
            file = CPMFile(self, tuple(extents), name, user, flags)
            file._stat_metadata.update(timestamps.get((user, raw), {}))
            children[name] = file
        return frozendict(children)
