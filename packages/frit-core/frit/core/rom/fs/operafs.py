# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only Opera filesystems of 3DO game discs.

   The on-disc layout follows the Portfolio headers and file driver in
   https://github.com/trapexit/portfolio_os/tree/master/src/filesystem.
   Avatar addresses use volume blocks. Directory links and interleave groups use the entry's own block size.
'''

import struct

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ._filesystem import _Children, _Directory, _Extent, _FilesystemFile, _Stream
from ..base import ROMFSImage
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import ClassVar, Final, Self

    from ..base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary


_DIRECTORY_HEADER: Final = struct.Struct('>i4xIII')
_ENTRY: Final = struct.Struct('>I8x5I32sI')
_AVATAR: Final = struct.Struct('>I')
_DIRECTORY: Final = 0x01
_LAST_IN_BLOCK: Final = 0x4000_0000
_LAST_IN_DIRECTORY: Final = 0x8000_0000
_AVATAR_BLOCK_MASK: Final = 0x00ff_ffff
_NAME_ESCAPES: Final = frozendict({ord(char): f'%{ord(char):02X}' for char in '%/\\:'})


@dataclass(frozen=True, slots=True, kw_only=True)
class _Allocation:
    '''Block layout shared by every avatar of a file or directory.'''

    avatars: tuple[int, ...]
    block_size: int
    blocks: int
    burst: int = 0
    gap: int = 0

    def extent(self: Self, start: int, size: int) -> _Extent:
        if self.gap:
            if not self.burst:
                raise ValueError('Invalid OperaFS interleave')
            return _Extent(start=start, size=size, unit=self.burst * self.block_size, gap=self.gap * self.block_size)
        return _Extent(start=start, size=size)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Entry:
    name: str
    directory: bool
    size: int
    allocation: _Allocation


class _OperaFile(_FilesystemFile['OperaFSImage']):
    '''A file with one or more interchangeable copies on disc.'''

    __slots__ = ('_avatars',)

    FORMAT: ClassVar[str] = 'OperaFS'

    def __init__(self: Self, image: OperaFSImage, entry: _Entry, avatars: tuple[int, ...]) -> None:
        super().__init__(image._source, image, (entry.allocation.extent(avatars[0], entry.size),), entry.name)
        self._avatars = avatars

    def _read_extent(self: Self, extent: _Extent, offset: int, count: int) -> bytes:
        for start in self._avatars:
            try:
                if data := super()._read_extent(replace(extent, start=start), offset, count):
                    return data
            except (OSError, ValueError):
                continue
        raise ValueError('Unreadable OperaFS file data')


class OperaFSImage(_Stream, ROMFSImage):
    '''A read-only filesystem over the user data of a 3DO disc track.

       Volume geometry and root avatars come from the parsed Opera volume header. An invalid root raises ValueError.
       Subdirectories are read on demand. Directory links and ancestor offsets are checked to prevent cycles.
    '''

    __slots__ = ('_block_size', '_children_map')

    FORMAT: ClassVar[str] = 'OperaFS'

    def __init__(
        self: Self, source: ROBinary, *, block_size: int, block_count: int,
        root_block_size: int, root_blocks: int, root_avatars: tuple[int, ...],
    ) -> None:
        with stream_lock(source):
            size = min(source.seek(0, 2), block_size * block_count)
        if block_size <= 0 or size <= 0:
            raise ValueError('Invalid OperaFS volume geometry')

        super().__init__(source, (_Extent(start=0, size=size),), '/')
        self._block_size = block_size
        root = _Allocation(avatars=root_avatars, block_size=root_block_size, blocks=root_blocks)
        entries, ancestors = self._directory(root, frozenset())
        self._children_map = _Children(self._children(entries, ancestors))

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    def _directory(self: Self, layout: _Allocation, ancestors: frozenset[int]) -> tuple[tuple[_Entry, ...], frozenset[int]]:
        if layout.block_size < _DIRECTORY_HEADER.size or not layout.blocks:
            raise ValueError('Invalid OperaFS directory geometry')

        for avatar in layout.avatars:
            start = (avatar & _AVATAR_BLOCK_MASK) * self._block_size
            try:
                return self._scan_directory(layout, start, ancestors)
            except (OSError, ValueError):
                continue
        raise ValueError('No readable OperaFS directory avatar')

    def _scan_directory(
        self: Self, layout: _Allocation, start: int, ancestors: frozenset[int],
    ) -> tuple[tuple[_Entry, ...], frozenset[int]]:
        unit = layout.block_size
        extent = layout.extent(start, layout.blocks * unit)
        entries: list[_Entry] = []
        visited: set[int] = set()
        block = 0

        while block != -1:
            if not 0 <= block < layout.blocks:
                raise ValueError('OperaFS directory link is out of range')
            offset = start + block * unit + (block * unit // extent.unit * extent.gap if extent.unit else 0)
            if offset in ancestors or offset in visited or offset + unit > self.size:
                raise ValueError('Cyclic or truncated OperaFS directory')
            visited.add(offset)

            with self._source_lock:
                self._source.seek(offset)
                data = self._source.read(unit)
            if len(data) != unit:
                raise ValueError('Truncated OperaFS directory block')

            block, _, end, cursor = _DIRECTORY_HEADER.unpack_from(data)
            if not _DIRECTORY_HEADER.size <= cursor <= end <= unit:
                raise ValueError('Invalid OperaFS directory block')
            while cursor < end:
                if cursor + _ENTRY.size > end:
                    raise ValueError('Truncated OperaFS directory record')
                flags, size, length, blocks, burst, gap, raw_name, copies = _ENTRY.unpack_from(data, cursor)
                cursor += _ENTRY.size
                avatars_end = cursor + (copies + 1) * _AVATAR.size
                if avatars_end > end:
                    raise ValueError('Truncated OperaFS avatar list')
                avatars = tuple(avatar for (avatar,) in _AVATAR.iter_unpack(data[cursor:avatars_end]))
                cursor = avatars_end
                name = raw_name.split(b'\0', 1)[0].decode('latin-1')
                if not name:
                    raise ValueError('Empty OperaFS filename')
                # Some mastered discs contain separators literally inside a component.
                name = name.replace('.', '%2E') if name in ('.', '..') else name.translate(_NAME_ESCAPES)
                allocation = _Allocation(avatars=avatars, block_size=size, blocks=blocks, burst=burst, gap=gap)
                entries.append(_Entry(name=name, directory=bool(flags & _DIRECTORY), size=length, allocation=allocation))
                if flags & _LAST_IN_DIRECTORY:
                    return tuple(entries), ancestors.union(visited)
                if flags & _LAST_IN_BLOCK:
                    break

        return tuple(entries), ancestors.union(visited)

    def _subdirectory(
        self: Self, layout: _Allocation, ancestors: frozenset[int],
    ) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        entries, path = self._directory(layout, ancestors)
        yield from self._children(entries, path)

    def _children(self: Self, entries: tuple[_Entry, ...], ancestors: frozenset[int]) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        for entry in entries:
            layout = entry.allocation
            if entry.directory:
                yield entry.name, _Directory(self, self._subdirectory(layout, ancestors), entry.name)
                continue

            if entry.size > layout.blocks * layout.block_size:
                raise ValueError('Invalid OperaFS file length')
            extent = layout.extent(0, entry.size)
            span = entry.size
            if extent.unit and span:
                span += (span - 1) // extent.unit * extent.gap

            avatars = tuple(
                start for avatar in layout.avatars
                if (start := (avatar & _AVATAR_BLOCK_MASK) * self._block_size) + span <= self.size
            )
            if not avatars:
                raise ValueError('OperaFS file lies outside the volume')
            yield entry.name, _OperaFile(self, entry, avatars)
