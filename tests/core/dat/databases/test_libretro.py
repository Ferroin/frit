# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.databases.libretro.'''

import io
import os
import sys
import zipfile

from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

import pytest

from frit.core.dat.databases import FRIT_PLUGINS, libretro as dblibretro
from frit.core.dat.databases.libretro import (
    DEFAULT_SOURCE_URL,
    LibretroDatabaseConfig,
    LibretroDatabasePlugin,
    LibretroFetchOptions,
    retroarch_database_paths,
)
from frit.core.dat.libretro import LibretroFetchError
from frit.core.dat.plugin import DatabasePluginConfig, FetchOptions
lazy from tests.helpers import FetchGeneration, fetched_files_path

if TYPE_CHECKING:
    from typing import Any, Final, Self


class _Packer(Protocol):
    __slots__ = ()

    def packb(self: Self, value: object, /) -> bytes: ...


_MSGPACK: Final = cast('_Packer', import_module('msgpack'))


def _make_rdb(records: tuple[dict[str, object], ...]) -> bytes:
    body = b''.join(_MSGPACK.packb(record) for record in records) + _MSGPACK.packb(None)
    offset = 0x10 + len(body)
    return b'RARCHDB\0' + offset.to_bytes(8, 'big') + body + _MSGPACK.packb({'count': len(records)})


def _plugin(tmp_path: Path, **options: object) -> LibretroDatabasePlugin:
    return LibretroDatabasePlugin(LibretroDatabaseConfig(state_dir=tmp_path / 'state', **cast('dict[str, Any]', options)))


def test_registered() -> None:
    '''The plugin MUST be provided by the built-in database module.'''
    assert FRIT_PLUGINS['libretro'] is LibretroDatabasePlugin
    assert LibretroDatabasePlugin.DB_INFO.db_id == 'libretro'
    assert LibretroDatabasePlugin.DB_INFO.dat_format == 'libretro-rdb'
    assert not LibretroDatabasePlugin.DB_INFO.remote


#: Directories for the XDG variables, which are absolute on every platform, unlike '/xdg' on Windows. The code under test
#: ignores XDG variables that are not absolute paths.
_XDG_CONFIG: Final = os.path.join(os.path.abspath(os.sep), 'xdg')
_XDG_DATA: Final = os.path.join(os.path.abspath(os.sep), 'data')


@pytest.mark.parametrize('platform, env, expected', [
    ('linux', {'XDG_CONFIG_HOME': _XDG_CONFIG, 'XDG_DATA_HOME': _XDG_DATA}, (
        Path(_XDG_CONFIG, 'retroarch/database/rdb'),
        Path('/home/u/.var/app/org.libretro.RetroArch/config/retroarch/database/rdb'),
        Path('/home/u/snap/retroarch/current/.config/retroarch/database/rdb'),
        Path(_XDG_DATA, 'Steam/steamapps/common/RetroArch/database/rdb'),
        Path('/home/u/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/common/RetroArch/database/rdb'),
        Path('/home/u/snap/steam/common/.local/share/Steam/steamapps/common/RetroArch/database/rdb'),
    )),
    ('linux', {'XDG_CONFIG_HOME': 'relative', 'XDG_DATA_HOME': 'relative'}, (
        Path('/home/u/.config/retroarch/database/rdb'),
        Path('/home/u/.var/app/org.libretro.RetroArch/config/retroarch/database/rdb'),
        Path('/home/u/snap/retroarch/current/.config/retroarch/database/rdb'),
        Path('/home/u/.local/share/Steam/steamapps/common/RetroArch/database/rdb'),
        Path('/home/u/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/common/RetroArch/database/rdb'),
        Path('/home/u/snap/steam/common/.local/share/Steam/steamapps/common/RetroArch/database/rdb'),
    )),
    ('linux', {}, (
        Path('/home/u/.config/retroarch/database/rdb'),
        Path('/home/u/.var/app/org.libretro.RetroArch/config/retroarch/database/rdb'),
        Path('/home/u/snap/retroarch/current/.config/retroarch/database/rdb'),
        Path('/home/u/.local/share/Steam/steamapps/common/RetroArch/database/rdb'),
        Path('/home/u/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/common/RetroArch/database/rdb'),
        Path('/home/u/snap/steam/common/.local/share/Steam/steamapps/common/RetroArch/database/rdb'),
    )),
    ('darwin', {}, (
        Path('/home/u/Library/Application Support/RetroArch/database/rdb'),
        Path('/Applications/RetroArch.app/Contents/Resources/database/rdb'),
        Path('/home/u/Library/Application Support/Steam/steamapps/common/RetroArch/RetroArch.app/Contents/Resources/database/rdb'),
        Path('/home/u/Library/Application Support/Steam/steamapps/common/RetroArch/database/rdb'),
    )),
    ('win32', {'APPDATA': '/appdata', 'ProgramFiles(x86)': '/pf86'}, (
        Path('/appdata/RetroArch/database/rdb'),
        Path('C:/RetroArch-Win64/database/rdb'),
        Path('C:/RetroArch-Win32/database/rdb'),
        Path('/pf86/Steam/steamapps/common/RetroArch/database/rdb'),
    )),
    ('win32', {'ProgramFiles': '/pf'}, (
        Path('/home/u/AppData/Roaming/RetroArch/database/rdb'),
        Path('C:/RetroArch-Win64/database/rdb'),
        Path('C:/RetroArch-Win32/database/rdb'),
        Path('/pf/Steam/steamapps/common/RetroArch/database/rdb'),
    )),
    ('win32', {}, (
        Path('/home/u/AppData/Roaming/RetroArch/database/rdb'),
        Path('C:/RetroArch-Win64/database/rdb'),
        Path('C:/RetroArch-Win32/database/rdb'),
        Path('C:/Program Files (x86)/Steam/steamapps/common/RetroArch/database/rdb'),
    )),
])
def test_retroarch_database_paths(
    monkeypatch: pytest.MonkeyPatch, platform: str, env: dict[str, str], expected: tuple[Path, ...],
) -> None:
    '''The default locations MUST follow where RetroArch keeps its database on each platform.'''
    monkeypatch.setattr(sys, 'platform', platform)
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: Path('/home/u')))
    for name in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'APPDATA', 'ProgramFiles(x86)', 'ProgramFiles'):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    assert retroarch_database_paths() == expected


def test_discover(tmp_path: Path) -> None:
    '''The first discover path holding RDB files MUST be used.'''
    empty, first, second = tmp_path / 'empty', tmp_path / 'first', tmp_path / 'second'
    for path in (empty, first / 'sub', second):
        path.mkdir(parents=True)
    (first / 'sub' / 'A.RDB').write_bytes(b'')
    (second / 'B.rdb').write_bytes(b'')

    plugin = _plugin(tmp_path, discover_paths=(tmp_path / 'missing', empty, first, second))
    assert plugin.sources() == (first,)
    assert _plugin(tmp_path, discover_paths=(empty,)).sources() == ()
    assert _plugin(tmp_path).discover_paths == retroarch_database_paths()


@pytest.mark.parametrize('force', [False, True])
def test_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, force: bool) -> None:
    '''Fetching MUST extract the archive members matching any pattern from the configured URL, keeping unchanged files unless forced.'''
    calls: list[tuple[str, Path, dict[str, object]]] = []

    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        calls.append((url, target, kwargs))
        return ()

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    plugin = LibretroDatabasePlugin(DatabasePluginConfig(state_dir=tmp_path / 'state'))
    plugin.fetch(options=FetchOptions(force=force, connection_retries=2))
    _plugin(tmp_path, source_url='https://example.invalid/db.zip').fetch()
    selected = _plugin(tmp_path, pattern='Nintendo*.rdb')
    selected.fetch(options=LibretroFetchOptions(force=force))
    selected.fetch(options=LibretroFetchOptions(force=force, pattern='Sega - *.rdb'))

    staging = cast('Path', FetchGeneration(plugin.fetch_path))
    assert calls == [
        (DEFAULT_SOURCE_URL, staging, {'pattern': None, 'connection_retries': 2, 'progress': None, 'skip_unchanged': not force}),
        ('https://example.invalid/db.zip', staging, {'pattern': None, 'connection_retries': 0, 'progress': None, 'skip_unchanged': True}),
        (DEFAULT_SOURCE_URL, staging, {
            'pattern': 'Nintendo*.rdb', 'connection_retries': 0, 'progress': None, 'skip_unchanged': not force,
        }),
        (DEFAULT_SOURCE_URL, staging, {
            'pattern': 'Sega - *.rdb', 'connection_retries': 0, 'progress': None, 'skip_unchanged': not force,
        }),
    ]


def test_fetch_removes_stale_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''RDB files that a fetch does not extract MUST be removed, leaving other files alone.'''
    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        kept = target / 'sub' / 'Kept.rdb'
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(b'kept')
        return (kept,)

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    plugin = _plugin(tmp_path)
    (fetched_files_path(plugin) / 'Removed.rdb').write_bytes(b'old')
    (fetched_files_path(plugin) / 'Excluded.RDB').write_bytes(b'old')
    (fetched_files_path(plugin) / 'notes.txt').write_bytes(b'other')

    plugin.fetch()

    assert sorted(str(path.relative_to(fetched_files_path(plugin))) for path in fetched_files_path(plugin).rglob('*') if path.is_file()) == [
        'notes.txt', os.path.join('sub', 'Kept.rdb'),
    ]


def test_invalid_pattern(tmp_path: Path) -> None:
    '''The configured pattern must be a string or null.'''
    with pytest.raises(TypeError, match='pattern must be a string or None'):
        _plugin(tmp_path, pattern=17)


def test_fetch_and_populate(tmp_path: Path) -> None:
    '''A fetched archive of RDB files MUST be parsed into a collection that matches against the databases.'''
    rdb = _make_rdb(({'name': 'Test Game', 'crc': bytes.fromhex('12345678'), 'rom_name': 'Test Game.sms'},))
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as output:
        output.writestr('nested/Sega - Master System - Mark III.rdb', rdb)
        output.writestr('nested/sega - lower.rdb', rdb)
        output.writestr('Nintendo.rdb', rdb)

    plugin = _plugin(tmp_path, source_url='https://example.invalid/db.zip', pattern='Sega*.rdb')
    original = dblibretro.fetch_database

    def fetch(url: str, target: Path, /, *, pattern: str | None, **kwargs: object) -> tuple[Path, ...]:
        return original(url, target, transport=lambda _: archive.getvalue(), pattern=pattern)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(dblibretro, 'fetch_database', fetch)
        plugin.fetch()

    assert tuple(path.relative_to(fetched_files_path(plugin)).as_posix() for path in fetched_files_path(plugin).rglob('*.rdb')) == (
        'nested/Sega - Master System - Mark III.rdb',
    )
    result = plugin.populate()
    assert result.updated and result.databases == 1
    collection = plugin.collection
    assert collection is not None
    assert [db.name for db in collection] == ['Sega - Master System - Mark III']
    assert [entry.name for entry in collection[0]] == ['Test Game']


def test_fetch_failure_keeps_previous_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A fetch that fails after some members were extracted MUST leave the previous files in place.'''
    assert LibretroDatabasePlugin.META.staged_fetch
    contents = {'A.rdb': b'old a', 'B.rdb': b'old b'}

    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        for name, data in contents.items():
            (target / f'.{name}.tmp').write_bytes(data)
            (target / f'.{name}.tmp').replace(target / name)

            if data.startswith(b'new'):
                raise LibretroFetchError('Archive truncated')

        return tuple(target / name for name in contents)

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    plugin = _plugin(tmp_path)
    plugin.fetch()
    contents = {'A.rdb': b'new a', 'B.rdb': b'new b'}

    with pytest.raises(LibretroFetchError, match='truncated'):
        plugin.fetch()

    assert {p.name: p.read_bytes() for p in fetched_files_path(plugin).iterdir()} == {'A.rdb': b'old a', 'B.rdb': b'old b'}
    assert sorted(p.name for p in plugin.state_path.iterdir()) == ['fetch.lock', 'fetched']
