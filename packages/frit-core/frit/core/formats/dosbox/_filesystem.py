# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only filesystems backed by a DOSBox Pure ZIP directory.'''

from typing import TYPE_CHECKING
lazy from datetime import datetime

from .._helpers.zip_package import ZIP_ERRORS, open_rom_zip
from ...rom.base import ROMFSDir, ROMFSFile, ROMFSImage
from ...rom.fs._filesystem import _Extent, _Stream
lazy from ...file.expansion import open_zip_entry

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import ClassVar, Self
    from zipfile import ZipInfo

    from ...rom.base import ROMPart


class _ZIPMember(_Stream, ROMFSFile):
    __slots__ = ('_entry', '_image')

    FORMAT: ClassVar[str] = 'DOSBox Pure ZIP'

    def __init__(self: Self, image: ZIPFilesystem, source: ROMPart, entry: ZipInfo, name: str) -> None:
        super().__init__(source, (_Extent(start=0, size=entry.file_size),), name)
        self._entry = entry
        self._image = image
        try:
            self._stat_metadata['modified'] = datetime(*entry.date_time).isoformat()
        except ValueError:
            pass

    @property
    def fs_image(self: Self) -> ROMFSImage:
        return self._image

    def _read_extent(self: Self, extent: _Extent, offset: int, count: int) -> bytes:
        try:
            with open_rom_zip(self._source) as archive, open_zip_entry(archive, self._entry) as member:
                member.seek(offset)
                return member.read(count)
        except ZIP_ERRORS as error:
            raise ValueError(f'Cannot read ZIP member {self._entry.filename!r}') from error


class _ZIPDirectory(ROMFSDir):
    __slots__ = ('_entries', '_image', '_name')

    def __init__(self: Self, image: ZIPFilesystem, name: str) -> None:
        self._entries: dict[str, _ZIPDirectory | _ZIPMember] = {}
        self._image = image
        self._name = name

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return frozendict(self._entries)

    @property
    def fs_image(self: Self) -> ROMFSImage:
        return self._image

    @property
    def name(self: Self) -> str:
        return self._name

    def add_directory(self: Self, name: str) -> _ZIPDirectory | None:
        entry = self._entries.get(name)
        if isinstance(entry, _ZIPMember):
            return None
        if entry is None:
            entry = _ZIPDirectory(self._image, name)
            self._entries[name] = entry
        return entry

    def add_member(self: Self, source: ROMPart, entry: ZipInfo, name: str) -> None:
        if name not in self._entries:
            self._entries[name] = _ZIPMember(self._image, source, entry, name)


class ZIPFilesystem(_Stream, ROMFSImage):
    '''The ZIP directory as a filesystem and the archive as its byte stream.'''
    __slots__ = ('_root',)

    FORMAT: ClassVar[str] = 'DOSBox Pure ZIP'

    def __init__(self: Self, source: ROMPart, entries: Sequence[ZipInfo]) -> None:
        super().__init__(source, (_Extent(start=0, size=source.size),), self.FORMAT)
        self._root = _ZIPDirectory(self, self.FORMAT)
        for entry in entries:
            path = entry.orig_filename.replace('\\', '/').removesuffix('/').split('/')
            if any(part in ('', '.', '..') or ':' in part or '\x00' in part for part in path):
                continue
            directory = self._root
            parents = path if entry.is_dir() else path[:-1]
            for name in parents:
                child = directory.add_directory(name)
                if child is None:
                    break
                directory = child
            else:
                if not entry.is_dir():
                    directory.add_member(source, entry, path[-1])

    @property
    def fs_image(self: Self) -> ROMFSImage:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._root.children
