# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.databases.fbneo.'''

import hashlib
import json

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from frit.core.dat.databases import FRIT_PLUGINS, _github as dbgithub
from frit.core.dat.databases._logiqx import DATPackConfig
from frit.core.dat.databases.fbneo import DEFAULT_SOURCE_URL, DOWNLOAD_LABEL, FBNeoDatabasePlugin
from frit.core.dat.plugin import DatabaseConfigError, DatabaseError, FetchOptions, ProgressUnit
lazy from tests.helpers import fetched_files_path

if TYPE_CHECKING:
    from collections.abc import Iterator
    from contextlib import AbstractContextManager
    from typing import Any, Self

_ARCADE = 'FinalBurn Neo (ClrMame Pro XML, Arcade only).dat'
_NES = 'FinalBurn Neo (ClrMame Pro XML, NES Games only).dat'


def _dat(name: str) -> bytes:
    return (
        '<?xml version="1.0"?>\n<datafile>\n\t<header>\n\t\t<name>FinalBurn Neo - Test</name>\n\t</header>\n'
        f'\t<game name="{name}">\n\t\t<description>Test</description>\n'
        f'\t\t<rom name="{name}.bin" size="4" crc="12345678"/>\n\t</game>\n</datafile>\n'
    ).encode()


def _sha(data: bytes) -> str:
    return hashlib.sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()


class _Response:
    __slots__ = ('content', 'reason', 'status_code', 'url')

    def __init__(self: Self, url: str, content: bytes) -> None:
        self.url = url
        self.content = content
        self.status_code = 200
        self.reason = 'OK'


class _Session:
    '''Serves `responses`, keyed by URL.'''
    __slots__ = ('headers', 'max_redirects')

    responses: dict[str, _Response] = {}
    requests: list[str] = []

    def __init__(self: Self, *, headers: dict[str, str], allow_incoming_cookies: bool) -> None:
        self.headers = headers
        self.max_redirects = 30

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, *args: object) -> None:
        pass

    def get(self: Self, url: str, *, timeout: float, headers: dict[str, str]) -> _Response:
        type(self).requests.append(url)
        return type(self).responses[url]


def _serve(monkeypatch: pytest.MonkeyPatch, files: dict[str, bytes], *, listing_url: str = DEFAULT_SOURCE_URL,
           extra: list[object] | None = None) -> None:
    listing = [
        {'type': 'file', 'name': name, 'sha': _sha(data), 'download_url': f'https://raw.invalid/{name}'} for name, data in files.items()
    ] + (extra or [])
    responses = {listing_url: _Response(listing_url, json.dumps(listing).encode())}
    responses |= {f'https://raw.invalid/{name}': _Response(name, data) for name, data in files.items()}
    monkeypatch.setattr(_Session, 'responses', responses)
    monkeypatch.setattr(_Session, 'requests', [])
    monkeypatch.setitem(vars(dbgithub), 'Session', _Session)
    monkeypatch.setattr(dbgithub, 'REMOTE_AVAILABLE', True)


def _plugin(tmp_path: Path, **options: object) -> FBNeoDatabasePlugin:
    return FBNeoDatabasePlugin(DATPackConfig(state_dir=tmp_path / 'state', **cast('dict[str, Any]', options)))


class _Step:
    __slots__ = ('count',)

    def __init__(self: Self) -> None:
        self.count = 0

    def advance(self: Self, count: int = 1, /) -> None:
        self.count += count

    def update(self: Self, completed: int, total: int | None, /) -> None:
        pass


def test_registered() -> None:
    '''The plugin MUST be provided by the built-in database module.'''
    assert FRIT_PLUGINS['fbneo'] is FBNeoDatabasePlugin
    info = FBNeoDatabasePlugin.DB_INFO
    assert (info.db_id, info.dat_format, info.remote, info.exportable) == ('fbneo', 'logiqx-xml', False, True)


def test_discover_and_populate(tmp_path: Path) -> None:
    '''DATs matching the pattern in the discover paths MUST be used when nothing has been fetched; there are no default paths.'''
    local = tmp_path / 'local'
    local.mkdir()
    (local / _ARCADE).write_bytes(_dat('arcade'))
    (local / _NES).write_bytes(_dat('nes'))

    assert _plugin(tmp_path).discover_paths == ()
    plugin = _plugin(tmp_path, discover_paths=(local,), pattern='*Arcade*')
    assert plugin.sources() == ((local / _ARCADE).resolve(),)
    plugin.populate()
    assert [len(db) for db in plugin.collection or ()] == [1]


def test_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Fetching MUST download listed DATs that changed and match the pattern, verify them, and remove other fetched DATs.'''
    files = {_ARCADE: _dat('arcade'), _NES: _dat('nes')}
    extra: list[object] = [
        {'type': 'file', 'name': 'readme.txt', 'sha': '0' * 40, 'download_url': 'https://raw.invalid/readme.txt'},
        {'type': 'file', 'name': 'a\\b.dat', 'sha': '0' * 40, 'download_url': 'https://raw.invalid/x'},
        {'type': 'dir', 'name': 'light'},
    ]
    _serve(monkeypatch, files, extra=extra)
    plugin = _plugin(tmp_path)
    (fetched_files_path(plugin) / 'old.dat').write_bytes(b'')
    (fetched_files_path(plugin) / 'keep.txt').write_bytes(b'')
    (fetched_files_path(plugin) / '.hidden.dat').write_bytes(b'')
    steps: list[tuple[str, int | None, ProgressUnit, _Step]] = []

    def progress(label: str, total: int | None, unit: ProgressUnit) -> AbstractContextManager[_Step]:
        @contextmanager
        def step() -> Iterator[_Step]:
            current = _Step()
            steps.append((label, total, unit, current))
            yield current
        return step()

    plugin.fetch(progress)
    assert sorted(p.name for p in fetched_files_path(plugin).iterdir()) == ['.hidden.dat', _ARCADE, _NES, 'keep.txt']
    assert [(label, total, unit, step.count) for label, total, unit, step in steps] == [(DOWNLOAD_LABEL, 2, ProgressUnit.ITEMS, 2)]

    _Session.requests.clear()
    plugin.fetch()
    assert _Session.requests == [DEFAULT_SOURCE_URL]

    _Session.requests.clear()
    plugin.fetch(options=FetchOptions(force=True))
    assert len(_Session.requests) == 3

    plugin.populate()
    assert sorted(len(db) for db in plugin.collection or ()) == [1, 1]

    nes_only = _plugin(tmp_path, pattern='*NES*')
    nes_only.fetch()
    assert sorted(p.name for p in fetched_files_path(nes_only).iterdir()) == ['.hidden.dat', _NES, 'keep.txt']


def test_fetch_source_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The source URL MUST replace the default listing.'''
    url = 'https://mirror.invalid/listing'
    _serve(monkeypatch, {_NES: _dat('nes')}, listing_url=url)
    plugin = _plugin(tmp_path, source_url=url)
    plugin.fetch()
    assert (fetched_files_path(plugin) / _NES).read_bytes() == _dat('nes')


def test_fetch_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A listing without matching DATs, a bad source URL, and a missing remote extra MUST be rejected.'''
    _serve(monkeypatch, {_NES: _dat('nes')})
    with pytest.raises(DatabaseError, match='No DATs .* match'):
        _plugin(tmp_path, pattern='*Arcade*').fetch()

    with pytest.raises(DatabaseConfigError, match='FinalBurn Neo database source URL'):
        _plugin(tmp_path, source_url='ftp://example.invalid/').fetch()

    monkeypatch.setattr(dbgithub, 'REMOTE_AVAILABLE', False)
    with pytest.raises(DatabaseError, match='remote'):
        _plugin(tmp_path).fetch()


def test_fetch_failure_keeps_previous_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A fetch that fails after a changed DAT was downloaded MUST leave the previous DATs in place.'''
    assert FBNeoDatabasePlugin.META.staged_fetch
    old = {_ARCADE: _dat('arcade'), _NES: _dat('nes')}
    _serve(monkeypatch, old)
    plugin = _plugin(tmp_path)
    plugin.fetch()

    new = {_ARCADE: _dat('arcade2'), _NES: _dat('nes2')}
    _serve(monkeypatch, new)
    missing = _Session.responses[f'https://raw.invalid/{_NES}']
    missing.status_code, missing.reason = 404, 'Not Found'

    with pytest.raises(DatabaseError, match='HTTP 404'):
        plugin.fetch()

    assert {p.name: p.read_bytes() for p in fetched_files_path(plugin).iterdir()} == old

    _serve(monkeypatch, new)
    plugin.fetch()
    assert {p.name: p.read_bytes() for p in fetched_files_path(plugin).iterdir()} == new
