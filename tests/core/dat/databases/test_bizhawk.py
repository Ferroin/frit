# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.databases.bizhawk.'''

import hashlib
import json
import os
import sys
import tempfile

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from frit.core.dat.databases import FRIT_PLUGINS, _github as dbgithub
from frit.core.dat.databases.bizhawk import DEFAULT_SOURCE_URL, DOWNLOAD_LABEL, BizHawkDatabasePlugin, bizhawk_gamedb_paths
from frit.core.dat.plugin import DatabaseConfigError, DatabaseError, DatabasePluginConfig, FetchOptions, ProgressUnit
lazy import frit.core.dat.plugin as plugin_module

lazy from tests.helpers import fetched_files_path

if TYPE_CHECKING:
    from collections.abc import Iterator
    from contextlib import AbstractContextManager
    from typing import Any, Self

_ROOT = b';comment\n#include gamedb_a.txt\n#includeuser gamedb_user.txt\n'
_SYSTEM = b'0123456789ABCDEF0123456789ABCDEF\t\tExample Game\tNES\n'


def _sha(data: bytes) -> str:
    return hashlib.sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()


class _Response:
    __slots__ = ('content', 'reason', 'status_code', 'url')

    def __init__(self: Self, url: str, content: bytes | None, status_code: int = 200) -> None:
        self.url = url
        self.content = content
        self.status_code = status_code
        self.reason = 'OK' if status_code == 200 else 'Not Found'


class _Session:
    '''Serves `responses`, keyed by URL; a value that is an exception is raised instead, once.'''
    __slots__ = ('headers', 'max_redirects')

    responses: dict[str, list[_Response | Exception]] = {}
    requests: list[tuple[str, str]] = []

    def __init__(self: Self, *, headers: dict[str, str], allow_incoming_cookies: bool) -> None:
        self.headers = headers
        self.max_redirects = 30

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, *args: object) -> None:
        pass

    def get(self: Self, url: str, *, timeout: float, headers: dict[str, str]) -> _Response:
        type(self).requests.append((url, headers['Accept']))
        queue = type(self).responses[url]
        result = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(result, Exception):
            raise result
        return result


def _serve(monkeypatch: pytest.MonkeyPatch, files: dict[str, bytes], *, listing_url: str = DEFAULT_SOURCE_URL,
           extra: list[object] | None = None) -> None:
    listing = [
        {'type': 'file', 'name': name, 'sha': _sha(data), 'download_url': f'https://raw.invalid/{name}'} for name, data in files.items()
    ] + (extra or [])
    responses: dict[str, list[_Response | Exception]] = {listing_url: [_Response(listing_url, json.dumps(listing).encode())]}
    responses |= {f'https://raw.invalid/{name}': [_Response(name, data)] for name, data in files.items()}
    monkeypatch.setattr(_Session, 'responses', responses)
    monkeypatch.setattr(_Session, 'requests', [])
    monkeypatch.setitem(vars(dbgithub), 'Session', _Session)
    monkeypatch.setattr(dbgithub, 'REMOTE_AVAILABLE', True)


def _plugin(tmp_path: Path, **options: object) -> BizHawkDatabasePlugin:
    return BizHawkDatabasePlugin(DatabasePluginConfig(state_dir=tmp_path / 'state', **cast('dict[str, Any]', options)))


def test_registered() -> None:
    '''The plugin MUST be provided by the built-in database module.'''
    assert FRIT_PLUGINS['bizhawk'] is BizHawkDatabasePlugin
    info = BizHawkDatabasePlugin.DB_INFO
    assert (info.db_id, info.dat_format, info.remote, info.exportable) == ('bizhawk', 'bizhawk-gamedb', False, True)


@pytest.mark.parametrize('platform, env, expected', [
    ('linux', {}, (Path('/opt/bizhawk/gamedb'), Path('/home/u/BizHawk/gamedb'))),
    ('win32', {'LOCALAPPDATA': '/local', 'ProgramFiles': '/pf', 'SCOOP': '/scoop'}, (
        Path('/local/Microsoft/WinGet/Packages/TASEmulators.BizHawk_Microsoft.Winget.Source_8wekyb3d8bbwe/gamedb'),
        Path('/pf/WinGet/Packages/TASEmulators.BizHawk_Microsoft.Winget.Source_8wekyb3d8bbwe/gamedb'),
        Path('/scoop/apps/bizhawk/current/gamedb'),
        Path('/home/u/BizHawk/gamedb'),
        Path('C:/BizHawk/gamedb'),
    )),
    ('win32', {}, (
        Path('/home/u/AppData/Local/Microsoft/WinGet/Packages/TASEmulators.BizHawk_Microsoft.Winget.Source_8wekyb3d8bbwe/gamedb'),
        Path('C:/Program Files/WinGet/Packages/TASEmulators.BizHawk_Microsoft.Winget.Source_8wekyb3d8bbwe/gamedb'),
        Path('/home/u/scoop/apps/bizhawk/current/gamedb'),
        Path('/home/u/BizHawk/gamedb'),
        Path('C:/BizHawk/gamedb'),
    )),
])
def test_bizhawk_gamedb_paths(monkeypatch: pytest.MonkeyPatch, platform: str, env: dict[str, str], expected: tuple[Path, ...]) -> None:
    '''The default locations MUST be the game database directories of the usual BizHawk installs on each platform.'''
    monkeypatch.setattr(sys, 'platform', platform)
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: Path('/home/u')))
    for name in ('LOCALAPPDATA', 'ProgramFiles', 'SCOOP'):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    assert bizhawk_gamedb_paths() == expected


def test_discover_and_populate(tmp_path: Path) -> None:
    '''The first discover path holding the entry file MUST be used, and only the entry file MUST be parsed.'''
    install = tmp_path / 'install'
    install.mkdir()
    (tmp_path / 'other').mkdir()
    (tmp_path / 'other' / 'gamedb_a.txt').write_bytes(_SYSTEM)
    (install / 'gamedb.txt').write_bytes(_ROOT)
    (install / 'gamedb_a.txt').write_bytes(_SYSTEM)
    single = tmp_path / 'single.txt'
    single.write_bytes(_SYSTEM)

    plugin = _plugin(tmp_path, discover_paths=(tmp_path / 'missing', tmp_path / 'other', install))
    assert plugin.sources() == (install,)
    plugin.populate()
    databases = list(plugin.collection or ())
    assert [(db.name, len(db)) for db in databases] == [('gamedb', 1)]

    (install / 'gamedb_a.txt').write_bytes(_SYSTEM * 2)
    assert plugin.needs_update

    file_plugin = _plugin(tmp_path / 'file', discover_paths=(single,))
    assert file_plugin.sources() == (single,)
    file_plugin.populate()
    assert [len(db) for db in file_plugin.collection or ()] == [1]

    assert _plugin(tmp_path, discover_paths=(tmp_path / 'other',)).sources() == ()
    assert _plugin(tmp_path).discover_paths == bizhawk_gamedb_paths()


class _Step:
    __slots__ = ('count',)

    def __init__(self: Self) -> None:
        self.count = 0

    def advance(self: Self, count: int = 1, /) -> None:
        self.count += count

    def update(self: Self, completed: int, total: int | None, /) -> None:
        pass


def test_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Fetching MUST download listed game database files that changed, verify them, and remove files no longer listed.'''
    files = {'gamedb.txt': _ROOT, 'gamedb_a.txt': _SYSTEM}
    extra: list[object] = [
        {'type': 'file', 'name': 'NesCarts.xml', 'sha': '0' * 40, 'download_url': 'https://raw.invalid/NesCarts.xml'},
        {'type': 'dir', 'name': 'gamedb_dir.txt'},
        'junk',
    ]
    _serve(monkeypatch, files, extra=extra)
    plugin = _plugin(tmp_path)
    (fetched_files_path(plugin) / 'gamedb_old.txt').write_bytes(b'')
    (fetched_files_path(plugin) / 'keep.dat').write_bytes(b'')
    steps: list[tuple[str, int | None, ProgressUnit, _Step]] = []

    def progress(label: str, total: int | None, unit: ProgressUnit) -> AbstractContextManager[_Step]:
        @contextmanager
        def step() -> Iterator[_Step]:
            current = _Step()
            steps.append((label, total, unit, current))
            yield current
        return step()

    plugin.fetch(progress)
    assert sorted(p.name for p in fetched_files_path(plugin).iterdir()) == ['gamedb.txt', 'gamedb_a.txt', 'keep.dat']
    assert (fetched_files_path(plugin) / 'gamedb_a.txt').read_bytes() == _SYSTEM
    assert [(label, total, unit, step.count) for label, total, unit, step in steps] == [(DOWNLOAD_LABEL, 2, ProgressUnit.ITEMS, 2)]
    assert _Session.requests[0] == (DEFAULT_SOURCE_URL, 'application/vnd.github+json')

    _Session.requests.clear()
    plugin.fetch()
    assert _Session.requests == [(DEFAULT_SOURCE_URL, 'application/vnd.github+json')]

    _Session.requests.clear()
    plugin.fetch(options=FetchOptions(force=True))
    assert len(_Session.requests) == 3

    plugin.populate()
    assert [len(db) for db in plugin.collection or ()] == [1]


def test_fetch_source_url_and_retries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The source URL MUST replace the default listing, and failed connections MUST be retried as configured.'''
    niquests = pytest.importorskip('niquests')
    url = 'https://mirror.invalid/listing'
    _serve(monkeypatch, {'gamedb.txt': _SYSTEM}, listing_url=url)
    _Session.responses[url].insert(0, niquests.ConnectionError('reset'))
    plugin = _plugin(tmp_path, source_url=url)
    plugin.fetch(options=FetchOptions(connection_retries=1))
    assert (fetched_files_path(plugin) / 'gamedb.txt').read_bytes() == _SYSTEM

    _Session.responses[url].insert(0, niquests.ConnectionError('reset'))
    with pytest.raises(DatabaseError, match='Failed to download'):
        _plugin(tmp_path, source_url=url).fetch()


@pytest.mark.parametrize('listing, message', [
    (b'not json', 'Invalid BizHawk game database listing'),
    (b'{}', 'not a directory listing'),
    (b'[]', 'does not include gamedb.txt'),
    (b'[{"type": "file", "name": "gamedb.txt", "sha": "x", "download_url": "https://raw.invalid/x"}]', 'Invalid .* entry'),
    (b'[{"type": "file", "name": "gamedb.txt", "sha": "' + b'0' * 40 + b'", "download_url": "file:///etc/passwd"}]', 'download URL'),
    (b'[{"type": "file", "name": "gamedb.txt", "sha": "' + b'0' * 40 + b'", "download_url": "https://a.invalid/1"},'
     b' {"type": "file", "name": "GAMEDB.txt", "sha": "' + b'0' * 40 + b'", "download_url": "https://a.invalid/2"}]', 'Duplicate'),
    (b'[{"type": "file", "name": "gamedb.txt", "sha": "' + b'0' * 40 + b'", "download_url": "https://raw.invalid/gamedb.txt"}]',
     'does not match'),
])
def test_fetch_invalid_listing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, listing: bytes, message: str) -> None:
    '''Invalid listings and downloads that do not match them MUST raise DatabaseError.'''
    _serve(monkeypatch, {'gamedb.txt': _SYSTEM})
    _Session.responses[DEFAULT_SOURCE_URL] = [_Response(DEFAULT_SOURCE_URL, listing)]
    with pytest.raises(DatabaseError, match=message):
        _plugin(tmp_path).fetch()


def test_fetch_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''HTTP errors and bad URLs MUST raise DatabaseError.'''
    _serve(monkeypatch, {'gamedb.txt': _SYSTEM})
    _Session.responses[DEFAULT_SOURCE_URL] = [_Response(DEFAULT_SOURCE_URL, None, 404)]
    with pytest.raises(DatabaseError, match='HTTP 404'):
        _plugin(tmp_path).fetch()

    with pytest.raises(DatabaseConfigError):
        _plugin(tmp_path, source_url='ftp://example.invalid/').fetch()


def test_fetch_request_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Request errors MUST be reported as database errors.'''
    niquests = pytest.importorskip('niquests')
    _serve(monkeypatch, {'gamedb.txt': _SYSTEM})
    _Session.responses[DEFAULT_SOURCE_URL] = [niquests.RequestException('bad')]
    with pytest.raises(DatabaseError, match='bad'):
        _plugin(tmp_path).fetch()


def test_fetch_without_remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Fetching without the remote extra MUST explain how to enable it.'''
    monkeypatch.setattr(dbgithub, 'REMOTE_AVAILABLE', False)
    with pytest.raises(DatabaseError, match='remote'):
        _plugin(tmp_path).fetch()


def test_fetch_write_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A file that cannot be moved into place MUST leave no temporary file behind.'''
    _serve(monkeypatch, {'gamedb.txt': _SYSTEM})

    def fail(*args: object) -> None:
        raise OSError('disk full')

    monkeypatch.setattr(plugin_module, 'replace_file', fail)
    plugin = _plugin(tmp_path)
    with pytest.raises(OSError, match='disk full'):
        plugin.fetch()
    assert plugin._published_fetch_path() is None
    assert sorted(p.name for p in plugin.state_path.iterdir()) == ['fetch.lock', 'fetched']
    assert not any(plugin.fetch_path.iterdir())


def test_fetch_failure_keeps_previous_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A fetch that fails after the entry file changed MUST leave the previous set of files in place.'''
    assert BizHawkDatabasePlugin.META.staged_fetch
    old = {'gamedb.txt': _ROOT, 'gamedb_a.txt': _SYSTEM}
    _serve(monkeypatch, old)
    plugin = _plugin(tmp_path)
    plugin.fetch()

    root = _ROOT + b'#include gamedb_b.txt\n'
    new = {'gamedb.txt': root, 'gamedb_b.txt': _SYSTEM.replace(b'Example', b'Other')}
    _serve(monkeypatch, new)
    _Session.responses['https://raw.invalid/gamedb_b.txt'] = [_Response('gamedb_b.txt', None, 404)]

    with pytest.raises(DatabaseError, match='HTTP 404'):
        plugin.fetch()

    assert {p.name: p.read_bytes() for p in fetched_files_path(plugin).iterdir()} == old
    assert sorted(p.name for p in plugin.state_path.iterdir()) == ['fetch.lock', 'fetched']

    _serve(monkeypatch, new)
    plugin.fetch()
    assert {p.name: p.read_bytes() for p in fetched_files_path(plugin).iterdir()} == new


def _nested_gamedb(directory: Path) -> None:
    '''Write a game database whose entry file includes a file that includes another in a subdirectory, and a missing user file.'''
    (directory / 'sub').mkdir(parents=True)
    (directory / 'gamedb.txt').write_bytes(b'#include gamedb_a.txt\n#includeuser gamedb_user.txt\n')
    (directory / 'gamedb_a.txt').write_bytes(b'#include sub/gamedb_b.txt\n')
    (directory / 'sub' / 'gamedb_b.txt').write_bytes(_SYSTEM)


def _names(plugin: BizHawkDatabasePlugin) -> list[str]:
    return sorted(entry.name for database in plugin.collection or () for entry in database)


def _stale(plugin: BizHawkDatabasePlugin) -> bool:
    '''Return needs_update, through a call so that type checkers do not narrow it between assertions.'''
    return plugin.needs_update


@pytest.mark.parametrize('form', ('file', 'directory'))
def test_included_file_changes(tmp_path: Path, form: str) -> None:
    '''Changes to included files, including creating a missing optional one, MUST make the parsed data out of date.'''
    install = tmp_path / 'install'
    _nested_gamedb(install)
    plugin = _plugin(tmp_path, discover_paths=(install / 'gamedb.txt' if form == 'file' else install,))
    plugin.populate()
    assert _names(plugin) == ['Example Game']
    assert not _stale(plugin)

    nested = install / 'sub' / 'gamedb_b.txt'
    nested.write_bytes(_SYSTEM.replace(b'Example', b'Changed'))
    os.utime(nested, ns=(1, 1))
    assert _stale(plugin)
    assert plugin.populate().updated
    assert _names(plugin) == ['Changed Game']
    assert not _stale(plugin)

    (install / 'gamedb_user.txt').write_bytes(b'FEDCBA9876543210FEDCBA9876543210\t\tUser Game\tNES\n')
    assert _stale(plugin)
    plugin.populate()
    assert _names(plugin) == ['Changed Game', 'User Game']
    assert not plugin.populate().updated


@pytest.mark.parametrize('form', ('file', 'directory'))
def test_export_includes(tmp_path: Path, form: str) -> None:
    '''Exports MUST hold the entry file and the files it includes at their relative paths, and load as the same database.'''
    install = tmp_path / 'install'
    _nested_gamedb(install)
    (install / 'unrelated.dat').write_bytes(b'')
    plugin = _plugin(tmp_path, discover_paths=(install / 'gamedb.txt' if form == 'file' else install,))
    plugin.populate()
    export = tmp_path / 'export'
    plugin.export(export)

    exported = sorted(str(path.relative_to(export)) for path in export.rglob('*') if path.is_file())
    expected = ['gamedb.txt', 'gamedb_a.txt', os.path.join('sub', 'gamedb_b.txt')]
    assert exported == (expected if form == 'file' else sorted([*expected, 'unrelated.dat']))

    copy = _plugin(tmp_path / 'copy', discover_paths=(export,))
    copy.populate()
    assert _names(copy) == _names(plugin) == ['Example Game']
    assert not list(Path(tempfile.gettempdir()).glob('.frit-bizhawk-*'))
