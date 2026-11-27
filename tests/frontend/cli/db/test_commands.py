# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for the database CLI commands.'''

from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast
lazy import json
lazy import os

import pytest

lazy from click.testing import CliRunner

lazy from frit.core.dat.databases import libretro as dblibretro
lazy from frit.core.dat.plugin import DatabaseError
lazy from frit.frontend.cli import _databases
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self



class _Packer(Protocol):
    def packb(self: Self, value: object, /) -> bytes: ...


_MSGPACK: Final = cast('_Packer', import_module('msgpack'))


def _make_rdb(name: str) -> bytes:
    body = _MSGPACK.packb({'name': name, 'crc': bytes(4)}) + _MSGPACK.packb(None)
    return b'RARCHDB\0' + (0x10 + len(body)).to_bytes(8, 'big') + body + _MSGPACK.packb({'count': 1})


@pytest.fixture
def config(tmp_path: Path, database_manager: object) -> Path:
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({
        'version': 0,
        'state-dir': str(tmp_path / 'state'),
        'plugins': {'frit.core.dat.databases': {'libretro': {'discover_paths': [str(tmp_path / 'lr_db')]}}},
    }))
    return path


def _invoke(config: Path, *args: str) -> object:
    result = CliRunner().invoke(CLI, ('-c', str(config), '--output-format', 'json', 'db', *args))
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_list(config: Path) -> None:
    '''db list MUST describe every database and the state of its local copy.'''
    report = cast('dict[str, dict[str, object]]', _invoke(config, 'list'))
    assert list(report) == ['libretro', 'retroachievements']
    assert report['libretro'] == {
        'description': 'The libretro game database, as used by RetroArch',
        'format': 'libretro-rdb',
        'homepage': 'https://github.com/libretro/libretro-database',
        'remote': False,
        'fetched': False,
        'populated': False,
        'needs_update': False,
    }
    assert report['retroachievements']['remote'] is True


def test_status(config: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''db status MUST report the paths of a database, and fail for an unknown database.'''
    local = config.parent / 'lr_db'
    local.mkdir()
    (local / 'A.rdb').write_bytes(_make_rdb('A'))
    state = config.parent / 'state' / 'libretro'
    assert _invoke(config, 'status', 'libretro') == {
        'description': 'The libretro game database, as used by RetroArch',
        'format': 'libretro-rdb',
        'homepage': 'https://github.com/libretro/libretro-database',
        'remote': False,
        'fetched': True,
        'populated': False,
        'needs_update': True,
        'fetch_path': str(state / 'dats'),
        'parsed_path': str(state / 'parsed'),
        'sources': [str(local)],
    }

    result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'status', 'missing'))
    assert result.exit_code != 0
    assert 'Unknown database' in caplog.text


def test_update_reports_errors(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''db update MUST report files that could not be parsed, and parse again only when files change or with --force.'''
    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        (target / 'Good.rdb').write_bytes(_make_rdb('Good'))
        (target / 'Bad.rdb').write_bytes(b'RARCHDB\0' + bytes(8))
        for path in target.iterdir():
            os.utime(path, ns=(1, 1))
        return ()

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    first = cast('dict[str, object]', _invoke(config, 'update', 'libretro'))
    assert (first['updated'], first['databases']) == (True, 1)
    assert [error['path'] for error in cast('list[dict[str, str]]', first['errors'])] == [
        str(config.parent / 'state' / 'libretro' / 'dats' / 'Bad.rdb'),
    ]
    assert _invoke(config, 'update', 'libretro') == {'database': 'libretro', 'updated': False, 'databases': 0, 'errors': []}
    assert cast('dict[str, object]', _invoke(config, 'update', 'libretro', '--force'))['updated'] is True


def test_get_database_overrides(config: Path) -> None:
    '''Overrides MUST give a copy of the plugin with the options that are not None replaced.'''
    CliRunner().invoke(CLI, ('-c', str(config), 'db', 'list'))
    plugin = _databases.get_database('libretro')
    assert _databases.get_database('libretro', source_url=None) is plugin
    copy = _databases.get_database('libretro', source_url='https://example.invalid/')
    assert copy is not plugin and type(copy) is type(plugin)
    assert copy.config.source_url == 'https://example.invalid/'
    assert copy.config.state_dir == plugin.config.state_dir


def test_database_collection_unparsable(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A database whose parsed data cannot be loaded MUST raise DatabaseError.'''
    local = config.parent / 'lr_db'
    local.mkdir()
    (local / 'A.rdb').write_bytes(_make_rdb('A'))
    CliRunner().invoke(CLI, ('-c', str(config), 'db', 'list'))
    plugin = _databases.get_database('libretro')
    monkeypatch.setattr(type(plugin), 'collection', property(lambda self: None))

    with pytest.raises(DatabaseError, match='could not be parsed'):
        _databases.database_collection(plugin, label='Parsing')


def test_shared_fetch_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Shared fetch progress MUST show every step as a task of one display, removing each step when it ends.'''
    monkeypatch.setattr(_databases, 'show_progress', lambda stream: True)
    tasks: list[object] = []

    class _Display:
        __slots__ = ()

        def __enter__(self: Self) -> Self:
            return self

        def __exit__(self: Self, *args: object) -> None:
            pass

        def add_task(self: Self, label: str, **kwargs: object) -> str:
            tasks.append(('add', label, kwargs))
            return label

        def update(self: Self, task: str, **kwargs: object) -> None:
            tasks.append(('update', task, kwargs))

        def remove_task(self: Self, task: str) -> None:
            tasks.append(('remove', task))

    monkeypatch.setattr(_databases, 'make_progress', lambda *args: _Display())
    with _databases.fetch_progress(shared=True) as progress:
        assert progress is not None
        with progress('A\tB', 2, _databases.ProgressUnit.ITEMS) as step:
            step.advance()
            step.update(2, 2)

    assert tasks == [
        ('add', 'A B', {'total': 2, 'unit': 'items'}),
        ('update', 'A B', {'advance': 1, 'refresh': True}),
        ('update', 'A B', {'completed': 2, 'total': 2, 'refresh': True}),
        ('remove', 'A B'),
    ]


def test_unconfigured_plugin(database_manager: object) -> None:
    '''Plugins without a state directory MUST report the error in db list.'''
    from frit.core.dat.plugin import database_plugins

    assert 'error' in database_plugins()['libretro'].status()
