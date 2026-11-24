# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared handling for standalone playlist ROMs.'''

from abc import abstractmethod
from typing import TYPE_CHECKING
lazy from os.path import abspath
lazy from pathlib import Path, PureWindowsPath

from ..rom.flat import FlatROM
from ..rom.hash import DeferredHash
lazy from ..file import open_file
lazy from ..file.node import Archive, ArchiveMemberBase, DirectoryBase, get_node
lazy from ..registry import FORMAT_REGISTRY
lazy from ..rom.exceptions import ROMTooSmall
lazy from ..types.exceptions import FRITException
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


class RAPlaylistHash(DeferredHash, name='RetroAchievements hash of the first playlist entry'):
    '''Delegate to the RetroAchievements hash of the first target.'''
    __slots__ = ('__value',)

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        target = retroachievements_target(rom)
        if target is not None:
            self.__value = target.hashes['retroachievements_hash'] or ''

    @property
    def value(self: Self) -> str:
        return self.__value


class PlaylistROM(FlatROM, base=True):
    '''Standalone playlist exposing the original bytes and ordered asset paths.'''
    __slots__ = ('__entries', '__follow_playlist_targets')

    def __init__(
        self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (),
        follow_playlist_targets: bool = True, **kwargs: Any,
    ) -> None:
        try:
            super().__init__(path, skip_container_formats=skip_container_formats)
        except ROMTooSmall as exc:
            raise InvalidFormat(f'{path} contains an empty {self.META.name}') from exc

        self.__follow_playlist_targets = follow_playlist_targets
        part = self['data']
        self.__entries = self._parse_entries(part.read())

        if not self.__entries:
            raise InvalidFormat(f'{path} does not contain a readable {self.META.name} with at least one entry')

        part.seek(0)

    @property
    def entries(self: Self) -> tuple[str, ...]:
        '''Paths as listed in the playlist, in their original order.'''
        return self.__entries

    def _first_target(self: Self) -> ROM | None:
        '''Load the first path, confining archive playlists to their own archive.'''
        if not self.__follow_playlist_targets:
            return None

        excluded = self.skip_container_formats
        source = get_node(self.path, skip_container_formats=excluded)
        entry = self.entries[0]
        path = Path(entry.replace('\\', '/'))
        if PureWindowsPath(entry).drive and not path.is_absolute():
            return None

        target = Path(abspath(source.path.parent / path))
        if isinstance(source, ArchiveMemberBase):
            archive_path = Path(abspath(source.archive.path))
            if path.is_absolute() or target == archive_path or not target.is_relative_to(archive_path):
                return None

            member = get_node(target, skip_container_formats=excluded)
            if not isinstance(member, ArchiveMemberBase) or Path(abspath(member.archive.path)) != archive_path:
                return None

        detected = FORMAT_REGISTRY.detect_format(target, skip_container_formats=excluded)
        if len(detected) != 1 or detected[0][1] < FormatMatch.EXTENSION_MATCH:
            return None

        fmt, _ = detected[0]
        return fmt(target, autopatch=False, skip_container_formats=excluded)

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


def retroachievements_target(rom: ROM) -> ROM | None:
    '''Return the ROM underlying a RetroAchievements hash or match.

       M3U delegates to its first entry. An unreadable target or a cycle has no hash.
    '''
    visited: set[Path] = set()
    while isinstance(rom, PlaylistROM) and rom.META.ra_hash is RAPlaylistHash:
        try:
            path = rom.path.resolve()
            if path in visited:
                return None
            visited.add(path)
            target = rom._first_target()
        except (FRITException, OSError, RuntimeError, ValueError):
            return None

        if target is None or target.META.ra_hash.NAME == 'Not Supported':
            return None

        rom = target

    return rom
