# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only XDVDFS filesystems of Microsoft Xbox game discs.

   The layout follows the XDVDFS description on the Xbox Development Wiki (https://xboxdevwiki.net/XDVDFS) and the
   reader in extract-xiso (https://github.com/XboxDev/extract-xiso, extract-xiso.c):

   - The volume descriptor is sector 32 (offset 0x10000) of the filesystem. It starts and ends (at offset 0x7EC) with
     the magic `MICROSOFT*XBOX*MEDIA`, and holds the sector and size in bytes of the root directory table and a
     FILETIME timestamp, all little-endian.
   - A directory table is a binary search tree of entries, each holding the offsets of its left and right subtrees
     from the start of the table in units of 4 bytes (0 for none), the start sector and size of the entry's data, its
     attributes, and the length and bytes of its name. Entries start on 4-byte boundaries and never cross a sector
     boundary. A table that starts with 0xFFFF, or has a size of 0, is empty.

   Names are decoded as Latin-1. Entries are listed in the order of an in-order walk of the tree, which is the order
   in which the tree sorts them. Directory tables are limited to 32 MiB, as in RetroArch's XDVDFS reader
   (libretro-common/formats/xdvdfs/xdvdfs.c).
'''

import struct

from typing import TYPE_CHECKING

from ._filesystem import _Children, _Directory, _Extent, _FilesystemFile, _Stream
from ._timestamps import filetime_timestamp
from ..base import ROMFSDir, ROMFSFile, ROMFSImage
lazy from ...util import file_size, preserve_stream_position

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import ClassVar, Final, Self

    from ...types.file import ROBinary

XDVDFS_MAGIC: Final = b'MICROSOFT*XBOX*MEDIA'
SECTOR_SIZE: Final = 0x800
VOLUME_OFFSET: Final = 0x1_0000
DIRECTORY_ATTRIBUTE: Final = 0x10

_TRAILING_MAGIC_OFFSET: Final = 0x7ec
_VOLUME: Final = struct.Struct('<20sIIQ')
_ENTRY: Final = struct.Struct('<HHIIBB')
_EMPTY: Final = 0xffff
_MAX_TABLE_SIZE: Final = 0x200_0000


def has_volume_descriptor(stream: ROBinary, offset: int = 0) -> bool:
    '''Whether an XDVDFS volume descriptor, with both of its magic strings, starts 0x10000 bytes after `offset`.'''
    with preserve_stream_position(stream):
        stream.seek(offset + VOLUME_OFFSET)
        sector = stream.read(SECTOR_SIZE)
    return (len(sector) == SECTOR_SIZE and sector.startswith(XDVDFS_MAGIC)
            and sector[_TRAILING_MAGIC_OFFSET:_TRAILING_MAGIC_OFFSET + len(XDVDFS_MAGIC)] == XDVDFS_MAGIC)


def lookup(directory: ROMFSDir, name: str) -> ROMFSDir | ROMFSFile | None:
    '''Find a child of a directory by name, ignoring ASCII case as the Xbox does, or return None if there is none.'''
    key = _fold(name)
    return next((child for child_name, child in directory.children.items() if _fold(child_name) == key), None)


def _fold(name: str) -> str:
    return ''.join(chr(ord(char) - 0x20) if 'a' <= char <= 'z' else char for char in name)


class XDVDFSFile(_FilesystemFile['XDVDFSImage']):
    '''An independently seekable file within an XDVDFS filesystem.

       Its metadata holds its `attributes` and the byte offset of its data within the filesystem as `extent_offset`.'''
    __slots__ = ()

    FORMAT: ClassVar[str] = 'XDVDFS'


class XDVDFSDirectory(_Directory['XDVDFSImage']):
    '''A directory within an XDVDFS filesystem whose children are read lazily.

       Its metadata holds its `attributes`.'''
    __slots__ = ()


class XDVDFSImage(_Stream, ROMFSImage):
    '''An XDVDFS filesystem over a read-only seekable binary stream starting at the start of the filesystem.

       The volume timestamp is exposed as `created` metadata when it is set. Raises ValueError if the volume
       descriptor is missing or the root directory table lies outside the stream, and when listing directories with
       malformed or cyclic directory tables, or entries whose data lies outside the stream.'''
    __slots__ = ('_children_map', '_root_sector', '_root_size')

    FORMAT: ClassVar[str] = 'XDVDFS'

    def __init__(self: Self, file: ROBinary, *, name: str = '') -> None:
        size = file_size(file)
        super().__init__(file, (_Extent(start=0, size=size),), name)

        if size < VOLUME_OFFSET + SECTOR_SIZE:
            raise ValueError('Truncated XDVDFS volume descriptor')

        descriptor = self._at(VOLUME_OFFSET, SECTOR_SIZE)
        magic, root_sector, root_size, timestamp = _VOLUME.unpack_from(descriptor)
        self._root_sector = int(root_sector)
        self._root_size = int(root_size)

        if magic != XDVDFS_MAGIC or descriptor[_TRAILING_MAGIC_OFFSET:_TRAILING_MAGIC_OFFSET + len(XDVDFS_MAGIC)] != XDVDFS_MAGIC:
            raise ValueError('Missing XDVDFS volume descriptor')

        self._check_table(self._root_sector, self._root_size)
        created = filetime_timestamp(timestamp)

        if created is not None:
            self._stat_metadata['created'] = created

        self._children_map = _Children(self._entries(self._root_sector, self._root_size, frozenset({self._root_sector})))

    def _check_table(self: Self, sector: int, size: int) -> None:
        if size > _MAX_TABLE_SIZE or sector * SECTOR_SIZE + size > self.size:
            raise ValueError('XDVDFS directory table outside image')

    def _entries(self: Self, sector: int, size: int, ancestors: frozenset[int]) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        table = self._at(sector * SECTOR_SIZE, size)

        if not table or table[:2] == b'\xff\xff':
            return

        visited: set[int] = set()
        # An explicit stack performs the in-order walk, holding each entry once before and once after its left subtree.
        stack: list[tuple[int, bool]] = [(0, False)]

        while stack:
            offset, expanded = stack.pop()

            if expanded:
                yield self._child(table, offset, ancestors)
                continue

            if offset in visited:
                raise ValueError('Cyclic XDVDFS directory tree')

            visited.add(offset)
            left, right, *_ = self._entry(table, offset)

            if right:
                stack.append((right * 4, False))

            stack.append((offset, True))

            if left:
                stack.append((left * 4, False))

    @staticmethod
    def _entry(table: bytes, offset: int) -> tuple[int, int, int, int, int, bytes]:
        within = offset % SECTOR_SIZE

        if offset + _ENTRY.size > len(table) or within + _ENTRY.size > SECTOR_SIZE:
            raise ValueError('XDVDFS directory entry outside directory table')

        left, right, sector, size, attributes, length = _ENTRY.unpack_from(table, offset)
        end = offset + _ENTRY.size + length

        if left == _EMPTY or not length or end > len(table) or within + _ENTRY.size + length > SECTOR_SIZE:
            raise ValueError('Invalid XDVDFS directory entry')

        return left, right, sector, size, attributes, table[offset + _ENTRY.size:end]

    def _child(self: Self, table: bytes, offset: int, ancestors: frozenset[int]) -> tuple[str, ROMFSDir | ROMFSFile]:
        _, _, sector, size, attributes, raw_name = self._entry(table, offset)
        name = raw_name.decode('latin-1')
        child: XDVDFSDirectory | XDVDFSFile

        if attributes & DIRECTORY_ATTRIBUTE:
            if sector in ancestors:
                raise ValueError('Cyclic XDVDFS directory tree')

            self._check_table(sector, size)
            child = XDVDFSDirectory(self, self._entries(sector, size, ancestors | {sector}), name)
        else:
            if sector * SECTOR_SIZE + size > self.size:
                raise ValueError('XDVDFS file data outside image')

            child = XDVDFSFile(self._source, self, (_Extent(start=sector * SECTOR_SIZE, size=size),), name)
            child._stat_metadata['extent_offset'] = sector * SECTOR_SIZE

        child._stat_metadata['attributes'] = attributes
        return name, child

    @property
    def root_sector(self: Self) -> int:
        '''The sector of the root directory table.'''
        return self._root_sector

    @property
    def root_size(self: Self) -> int:
        '''The size in bytes of the root directory table.'''
        return self._root_size

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map
