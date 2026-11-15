# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only CP/M 2.2 filesystems in the formats used by AMSDOS on the Amstrad CPC.

   The filesystem is read from a stream of 512-byte sectors, track by track, after the
   reserved tracks. Blocks are 1024 bytes, and the first two blocks hold the 64 directory
   entries. With fewer than 256 blocks, each directory entry describes one logical extent
   of up to 16 blocks (16 KiB).

   A directory entry is 32 bytes: the user number (E5 for deleted entries), an 8-byte name
   and 3-byte extension whose high bits are attribute flags (read-only, system, and archived
   on the extension bytes), the extent number low byte EX, S1, the extent number high byte
   S2, the number of 128-byte records in the extent RC, and 16 one-byte block numbers.
   Entries with user numbers above 15, such as disk labels, are ignored.

   Files consist of the blocks of their extents in extent order, truncated to the number of
   records given by the RC fields. They are named NAME.EXT, prefixed with `N:` for user
   numbers N other than 0. AMSDOS headers, if present, are left in the file data.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom._filesystem',
    'frit.core.rom.base',
    'frit.core.types.frozen',
    'typing',
)

from typing import TYPE_CHECKING

from ...rom._filesystem import _Extent, _FilesystemFile, _Stream
from ...rom.base import ROMFSImage
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import ClassVar, Final, Self

    from ...rom.base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary

SECTOR_SIZE: Final = 0x200
BLOCK_SIZE: Final = 0x400
_DIRECTORY_BLOCKS: Final = 2
_ENTRY_SIZE: Final = 0x20
_RECORD: Final = 0x80
_EXTENT_RECORDS: Final = 0x80

# Formats by the record number of the first sector of a track:
# (name, reserved tracks, sectors per track).
FORMATS: Final = frozendict({
    0xc1: ('Data', 0, 9),
    0x41: ('System', 2, 9),
    0x01: ('IBM', 1, 8),
})


class CPMFile(_FilesystemFile['CPMImage']):
    '''A file in a CP/M filesystem.'''
    __slots__ = ('_user', '_flags')

    FORMAT: ClassVar[str] = 'CP/M'

    def __init__(self: Self, image: CPMImage, extents: tuple[_Extent, ...], name: str, user: int, flags: int) -> None:
        super().__init__(image._source, image, extents, name)
        self._user = user
        self._flags = flags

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
    '''A CP/M filesystem over a stream of 512-byte sectors.

       `reserved` is the number of reserved tracks, and `sectors` the number of sectors per
       track. Raises ValueError if the image is too small for its directory, or if the
       directory refers to blocks outside the disk.'''
    __slots__ = ('_data', '_blocks', '_children_map', '_format')

    FORMAT: ClassVar[str] = 'CP/M'

    def __init__(self: Self, source: ROBinary, *, reserved: int, sectors: int, tracks: int, name: str = '') -> None:
        size = source.seek(0, 2)
        super().__init__(source, (_Extent(start=0, size=size),), name)
        self._data = reserved * sectors * SECTOR_SIZE
        self._blocks = min((tracks - reserved) * sectors * SECTOR_SIZE, size - self._data) // BLOCK_SIZE
        if self._blocks < _DIRECTORY_BLOCKS or self._blocks > 0x100:
            raise ValueError('Unsupported CP/M disk size')
        self._children_map = self._scan(self._at(self._data, _DIRECTORY_BLOCKS * BLOCK_SIZE))

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @property
    def blocks(self: Self) -> int:
        '''The number of blocks in the data area.'''
        return self._blocks

    def _scan(self: Self, directory: bytes) -> frozendict[str, ROMFSDir | ROMFSFile]:
        files: dict[tuple[int, bytes], list[bytes]] = {}
        for offset in range(0, len(directory), _ENTRY_SIZE):
            entry = directory[offset:offset + _ENTRY_SIZE]
            if entry[0] > 15:
                continue
            files.setdefault((entry[0], bytes(c & 0x7f for c in entry[1:0xc])), []).append(entry)
        children: dict[str, ROMFSDir | ROMFSFile] = {}
        for (user, raw), entries in files.items():
            entries.sort(key=lambda e: (e[0xe] << 5) | (e[0xc] & 0x1f))
            stem, extension = raw[:8].decode('latin-1').rstrip(' '), raw[8:].decode('latin-1').rstrip(' ')
            name = f'{stem}.{extension}' if extension else stem
            if user:
                name = f'{user}:{name}'
            extents: list[_Extent] = []
            remaining = sum(min(e[0xf], _EXTENT_RECORDS) * _RECORD for e in entries)
            for entry in entries:
                for block in entry[0x10:0x20]:
                    if not block or not remaining:
                        continue
                    if block >= self._blocks:
                        raise ValueError('CP/M block outside disk')
                    count = min(BLOCK_SIZE, remaining)
                    start = self._data + block * BLOCK_SIZE
                    if extents and extents[-1].start is not None and extents[-1].start + extents[-1].size == start:
                        extents[-1] = _Extent(start=extents[-1].start, size=extents[-1].size + count)
                    else:
                        extents.append(_Extent(start=start, size=count))
                    remaining -= count
            flags = (entries[0][9] >> 7) | ((entries[0][10] >> 7) << 1) | ((entries[0][11] >> 7) << 2)
            children[name] = CPMFile(self, tuple(extents), name, user, flags)
        return frozendict(children)
