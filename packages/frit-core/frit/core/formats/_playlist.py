# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared handling for standalone playlist ROMs.'''

from abc import abstractmethod
from typing import TYPE_CHECKING
lazy from pathlib import Path

from ..rom.flat import FlatROM
from ..rom.hash import DeferredHash
lazy from ..file import open_file
lazy from ..file.node import Archive, DirectoryBase, get_node
lazy from ..rom.exceptions import ROMTooSmall
lazy from ..types.format import FormatMatch, InvalidFormat
lazy from ..util import has_extension, stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection
    from typing import Any, Self

    from ..file import FileObjectInfo
    from ..rom.base import ROM
    from ..types.file import ROBinary
    from ..types.info import InfoDict


class LibRetroPlaylistCRC(DeferredHash, name='Default playlist CRC'):
    '''Libretro playlist ID for a playlist without a matched disc database entry.'''
    __slots__ = ()

    def update(self: Self, rom: ROM) -> None: ...

    @property
    def value(self: Self) -> str:
        return '00000000|crc'


class PlaylistROM(FlatROM, base=True):
    '''Standalone playlist exposing the original bytes and ordered asset paths.'''
    __slots__ = ('__entries',)

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        try:
            super().__init__(path, skip_container_formats=skip_container_formats)
        except ROMTooSmall as exc:
            raise InvalidFormat(f'{path} contains an empty {self.META.name}') from exc

        part = self['data']
        self.__entries = self._parse_entries(part.read())

        if not self.__entries:
            raise InvalidFormat(f'{path} does not contain a readable {self.META.name} with at least one entry')

        part.seek(0)

    @property
    def entries(self: Self) -> tuple[str, ...]:
        '''Paths as listed in the playlist, in their original order.'''
        return self.__entries

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'entries': self.entries}

    @classmethod
    def _match_format(
        cls: type[PlaylistROM],
        file: Path | FileObjectInfo,
        *args: Any,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        node = get_node(file, skip_container_formats=skip_container_formats) if isinstance(file, Path) else file.node

        if isinstance(node, Archive):
            return FormatMatch.UNDETECTABLE

        if isinstance(node, DirectoryBase) or ignore_extensions or not has_extension(node.file_name, cls.META.file_extensions):
            return FormatMatch.NO_MATCH

        if isinstance(file, Path):
            with open_file(file, skip_container_formats=skip_container_formats) as info:
                return cls._match_playlist(info.file)

        return cls._match_playlist(file.unpatched_file)


    @classmethod
    def _match_playlist(cls: type[PlaylistROM], stream: ROBinary) -> FormatMatch:
        with stream_lock(stream):
            position = stream.tell()

            try:
                stream.seek(0)
                data = stream.read()
            finally:
                stream.seek(position)

        return FormatMatch.HEURISTIC_MATCH if cls._parse_entries(data) else FormatMatch.BAD_STRUCTURE

    @staticmethod
    @abstractmethod
    def _parse_entries(data: bytes) -> tuple[str, ...]:
        '''Return ordered asset paths, or an empty tuple for an invalid playlist.'''
