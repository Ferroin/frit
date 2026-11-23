# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''M3U playlists for multi-disc and multi-disk software.'''

import re

from typing import TYPE_CHECKING, Final
lazy from pathlib import Path

from .._platform import Platform
from ...rom.base import ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, RANotSupported
lazy from ...file import open_file
lazy from ...file.node import Archive, DirectoryBase, get_node
lazy from ...rom.exceptions import ROMTooSmall
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import has_extension, stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection
    from typing import Any, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROM
    from ...types.file import ROBinary
    from ...types.info import InfoDict

_BINARY_CONTROL: Final = re.compile(rb'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')


def _entries(data: bytes) -> tuple[str, ...]:
    '''Parse path lines in a plain or extended M3U playlist.'''
    if _BINARY_CONTROL.search(data):
        return ()

    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        try:
            text = data.decode('cp1252')
        except UnicodeDecodeError:
            return ()

    return tuple(line for raw_line in text.splitlines() if (line := raw_line.strip()) and not line.startswith('#'))


def _match_playlist(stream: ROBinary) -> FormatMatch:
    '''Validate the playlist text while preserving the stream position.'''
    with stream_lock(stream):
        position = stream.tell()

        try:
            stream.seek(0)
            data = stream.read()
        finally:
            stream.seek(position)

    return FormatMatch.HEURISTIC_MATCH if _entries(data) else FormatMatch.BAD_STRUCTURE


class _LibRetroM3UCRC(DeferredHash, name='Default playlist CRC'):
    '''Libretro playlist ID for an M3U without a matched disc database entry.'''
    __slots__ = ()

    def update(self: Self, rom: ROM) -> None: ...

    @property
    def value(self: Self) -> str:
        return '00000000|crc'


class M3UPlaylist(
    FlatROM,
    name='M3U Playlist',
    id='m3u',
    file_extensions=frozenset({'.m3u'}),
    platform=Platform.UNKNOWN,
    media_types=(ROMMedia.DIGITAL_FILE,),
    ra_hash=RANotSupported,
    lr_crc=_LibRetroM3UCRC,
    supports_softpatching=False,
):
    '''Standalone playlist ROM with ordered path entries and the original playlist bytes.'''
    __slots__ = ('__entries',)

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        try:
            super().__init__(path, skip_container_formats=skip_container_formats)
        except ROMTooSmall as exc:
            raise InvalidFormat(f'{path} contains an empty M3U playlist') from exc

        part = self['data']
        self.__entries = _entries(part.read())

        if not self.__entries:
            raise InvalidFormat(f'{path} does not contain a readable M3U playlist with at least one entry')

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
        cls: type[M3UPlaylist],
        file: Path | FileObjectInfo,
        *args: Any,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        node = get_node(file, skip_container_formats=skip_container_formats) if isinstance(file, Path) else file.node

        if isinstance(node, Archive):
            return FormatMatch.UNDETECTABLE

        # Plain playlists have no signature that distinguishes them from other text files.
        if isinstance(node, DirectoryBase) or ignore_extensions or not has_extension(node.file_name, cls.META.file_extensions):
            return FormatMatch.NO_MATCH

        if isinstance(file, Path):
            with open_file(file, skip_container_formats=skip_container_formats) as info:
                return _match_playlist(info.file)

        return _match_playlist(file.unpatched_file)


FORMATS: Final = (M3UPlaylist,)
