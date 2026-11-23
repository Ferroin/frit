# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''M3U playlist tests based on https://docs.libretro.com/guides/disc-swapping/.'''

from typing import TYPE_CHECKING
lazy from zipfile import ZipFile
lazy from zlib import crc32

import pytest

lazy from frit.core.file import open_file
lazy from frit.core.formats.media import M3UPlaylist
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(('name', 'data', 'entries'), (
    ('Game.M3U', b'discs/Game (Disc 1).cue\nGame (Disc 2).chd', ('discs/Game (Disc 1).cue', 'Game (Disc 2).chd')),
    ('Game.m3u', b'\xef\xbb\xbf#EXTM3U\r\n\r\n #EXTINF:-1,Disc 1\r\n  /games/Caf\xc3\xa9.chd  \r\n', ('/games/Café.chd',)),
    ('Game.m3u', b'# Game\rD:\\Jeux\\Caf\xe9.chd\rD:\\Jeux\\Caf\xe9.chd\r', ('D:\\Jeux\\Café.chd', 'D:\\Jeux\\Café.chd')),
))
def test_playlist_rom(tmp_path: Path, name: str, data: bytes, entries: tuple[str, ...]) -> None:
    path = tmp_path / name
    path.write_bytes(data)

    assert FORMAT_REGISTRY.detect_format(path) == [(M3UPlaylist, FormatMatch.HEURISTIC_MATCH)]
    rom = FORMAT_REGISTRY['m3u'](path)
    assert isinstance(rom, M3UPlaylist)
    assert rom.entries == entries
    assert rom.info['entries'] == entries
    assert rom['data'].read() == data
    assert rom.hashes['crc32'] == f'{crc32(data):08x}'
    assert rom.hashes['libretro_crc'] == '00000000|crc'
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'


@pytest.mark.parametrize('data', (b'', b'#EXTM3U\n# Only comments\n', b'\x00disc.chd', b'\x81'))
def test_invalid_playlist(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / 'game.m3u'
    path.write_bytes(data)

    assert M3UPlaylist.file_match(path) == FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(path) == []
    with pytest.raises(InvalidFormat):
        M3UPlaylist(path)


def test_playlist_detection_requires_extension(tmp_path: Path) -> None:
    path = tmp_path / 'game.txt'
    path.write_bytes(b'Game.chd\n')
    assert M3UPlaylist.file_match(path) == FormatMatch.NO_MATCH

    playlist = path.with_suffix('.m3u')
    path.rename(playlist)
    assert M3UPlaylist.file_match(playlist, ignore_extensions=True) == FormatMatch.NO_MATCH

    directory = tmp_path / 'directory.m3u'
    directory.mkdir()
    assert M3UPlaylist.file_match(directory) == FormatMatch.NO_MATCH


def test_playlist_inside_zip(tmp_path: Path) -> None:
    archive_path = tmp_path / 'playlists.zip'
    with ZipFile(archive_path, 'w') as archive:
        archive.writestr('game.m3u', 'Game.chd\n')

    assert M3UPlaylist.file_match(archive_path) == FormatMatch.UNDETECTABLE
    assert FORMAT_REGISTRY.detect_format(archive_path) == [(M3UPlaylist, FormatMatch.HEURISTIC_MATCH)]
    assert M3UPlaylist(archive_path).entries == ('Game.chd',)

    with open_file(archive_path / 'game.m3u') as info:
        info.unpatched_file.seek(4)
        assert M3UPlaylist.file_match(info) == FormatMatch.HEURISTIC_MATCH
        assert info.unpatched_file.tell() == 4
