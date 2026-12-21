# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''M3U playlists for multi-disc and multi-disk software.'''

import re

from typing import Final

from ..platform import Platform
from ...rom.base import ROMMedia
from ...rom.helpers.playlist import LibRetroPlaylistCRC, PlaylistROM, RAPlaylistHash
from ...types.format import PRIORITY_HEURISTIC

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


class M3UPlaylist(
    PlaylistROM,
    name='M3U Playlist',
    id='m3u',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.m3u'}),
    platform=Platform.UNKNOWN,
    media_types=(ROMMedia.DIGITAL_FILE,),
    ra_hash=RAPlaylistHash,
    lr_crc=LibRetroPlaylistCRC,
    supports_softpatching=False,
):
    '''Standalone playlist ROM with ordered path entries and the original playlist bytes.'''
    __slots__ = ()

    _parse_entries = staticmethod(_entries)


FORMATS: Final = (M3UPlaylist,)
