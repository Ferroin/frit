# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the database MCP tools.'''

from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast
lazy import base64
lazy import dataclasses
lazy import os

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from frit.config import Config, load_plugin_modules
lazy from frit.core.dat.databases import libretro as dblibretro
lazy from frit.core.dat.databases.libretro import LibretroDatabasePlugin
lazy from frit.core.dat.plugin import database_plugin
lazy from frit.frontend.mcp.tools import create_tools
lazy from tests.helpers import fetched_files_path

from .helpers import IN_PROCESS

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any, Self


class _Packer(Protocol):
    __slots__ = ()

    def packb(self: Self, value: object, /) -> bytes: ...


def _make_rdb(name: str) -> bytes:
    packer = cast('_Packer', import_module('msgpack'))
    body = packer.packb({'name': name, 'crc': bytes(4)}) + packer.packb(None)
    return b'RARCHDB\0' + (0x10 + len(body)).to_bytes(8, 'big') + body + packer.packb({'count': 1})


@pytest.fixture
def tools(tmp_path: Path, database_manager: object) -> dict[str, Callable[..., dict[str, object]]]:
    config = Config.model_validate({
        'version': 1,
        'concurrency': IN_PROCESS,
        'state-dir': str(tmp_path / 'state'),
        'plugins': {'frit.core.dat.databases': {'libretro': {'discover_paths': [str(tmp_path / 'lr_db')]}}},
    })
    load_plugin_modules(config)
    return create_tools(config)


def test_db_list(tools: dict[str, Callable[..., dict[str, object]]]) -> None:
    '''db_list MUST describe every database without local paths.'''
    result = cast('dict[str, dict[str, object]]', tools['db_list']()['result'])
    assert list(result) == ['bizhawk', 'fbneo', 'libretro', 'lost_level_archive', 'mame', 'nointro', 'redump', 'retroachievements', 'tosec']
    assert result['libretro'] == {
        'description': 'The libretro game database, as used by RetroArch',
        'format': 'libretro-rdb',
        'homepage': 'https://github.com/libretro/libretro-database',
        'remote': False,
        'exportable': True,
        'fetchable': True,
        'fetched': False,
        'populated': False,
        'incomplete': False,
        'needs_update': False,
    }


def test_db_update(tools: dict[str, Callable[..., dict[str, object]]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''db_update MUST fetch and parse a database in one step, and report files that cannot be parsed by name only.'''
    calls: list[dict[str, object]] = []

    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        calls.append(kwargs)
        (target / 'Good.rdb').write_bytes(_make_rdb('Good'))
        (target / 'Bad.rdb').write_bytes(b'RARCHDB\0' + bytes(8))
        for path in target.iterdir():
            os.utime(path, ns=(1, 1))
        return tuple(target.rglob('*.rdb'))

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    result = cast('dict[str, object]', tools['db_update'](db_id='libretro')['result'])
    errors = cast('list[dict[str, str]]', result.pop('errors'))
    assert result == {'database': 'libretro', 'updated': True, 'databases': 1, 'incomplete': True}
    assert [error['file'] for error in errors] == ['Bad.rdb']
    assert str(tmp_path) not in str(errors)
    assert calls == [{'pattern': None, 'connection_retries': 3, 'progress': None, 'skip_unchanged': True}]
    # Parsed data that is missing a database is parsed again by every update.
    again = cast('dict[str, object]', tools['db_update'](db_id='libretro')['result'])
    assert (again['updated'], again['databases'], [error['file'] for error in cast('list[dict[str, str]]', again['errors'])]) == (
        True, 1, ['Bad.rdb'],
    )
    assert cast('dict[str, object]', tools['db_update'](db_id='libretro', force=True)['result'])['updated'] is True
    assert calls[-1] == {'pattern': None, 'connection_retries': 3, 'progress': None, 'skip_unchanged': False}

    def fail(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        raise OSError('synthetic failure')

    monkeypatch.setattr(dblibretro, 'fetch_database', fail)
    with pytest.raises(ToolError, match='Updating the libretro database failed: synthetic failure'):
        tools['db_update'](db_id='libretro')

    with pytest.raises(ToolError, match='Unknown database'):
        tools['db_update'](db_id='missing')


def test_db_update_match(tools: dict[str, Callable[..., dict[str, object]]], monkeypatch: pytest.MonkeyPatch) -> None:
    '''db_update MUST apply match values with the semantics of the database, and report invalid ones as tool errors.'''
    from frit.core.dat.databases import redump

    def fetch(plugin: redump.RedumpDatabasePlugin, target: Path, progress: object, options: object, /) -> None:
        assert (plugin.config.systems, plugin.config.pattern) == (('PSX',), 'Example*')
        (target / 'Example.dat').write_text('''<datafile><header><name>Example</name><description>Example</description></header>
<game name="Sample"><description>Sample</description><rom name="sample.bin" size="1" crc="d202ef8d"/></game>
</datafile>''')

    monkeypatch.setattr(redump.RedumpDatabasePlugin, '_fetch', fetch)
    result = tools['db_update'](db_id='redump', match=['PSX', 'Example*'])['result']
    assert result == {'database': 'redump', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': []}

    with pytest.raises(ToolError, match='does not support match values'):
        tools['db_update'](db_id='bizhawk', match=['*'])


def test_db_update_libretro_match(
    tools: dict[str, Callable[..., dict[str, object]]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A libretro update accepts one archive basename glob.'''
    patterns: list[object] = []

    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        patterns.append(kwargs['pattern'])
        path = target / 'Game.rdb'
        path.write_bytes(_make_rdb('Game'))
        return (path,)

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    result = tools['db_update'](db_id='libretro', match=['Nintendo*.rdb'])['result']
    assert result == {'database': 'libretro', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': []}
    with pytest.raises(ToolError, match='accepts only one match value'):
        tools['db_update'](db_id='libretro', match=['Nintendo*', 'Sega*'])
    assert patterns == ['Nintendo*.rdb']


@pytest.mark.usefixtures('stub_ra_transport')
def test_db_update_ra_match(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, database_manager: object) -> None:
    '''A one-off MCP refresh overrides the fetch selection and preserves the published console set.'''
    from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin
    from frit.core.dat.plugin import database_plugin
    from frit.core.dat.retroachievements.api import HTTPReply, RetroAchievementsClient
    from tests.core.dat.retroachievements.conftest import API_KEY

    config = Config.model_validate({
        'version': 1, 'concurrency': IN_PROCESS, 'state-dir': str(tmp_path),
        'plugins': {'frit.core.dat.databases': {'retroachievements': {'consoles': [11], 'api_key': API_KEY}}},
    })
    load_plugin_modules(config)
    tools = create_tools(config)

    def request(self: RetroAchievementsClient, endpoint: str, **params: int) -> tuple[HTTPReply, object]:
        assert endpoint == 'API_GetGameList.php'
        return HTTPReply(body=b''), []

    monkeypatch.setattr(RetroAchievementsClient, 'request_cached', request)
    plugin = database_plugin('retroachievements')
    assert isinstance(plugin, RetroAchievementsDatabasePlugin)
    cache = plugin.cache()
    tools['db_update']('retroachievements')
    assert cache.selection() == (11,)
    tools['db_update']('retroachievements', match=['3'])
    assert cache.selection() == (11,)
    assert cache.inventory_exists(3)


def test_db_update_local_only(
    tools: dict[str, Callable[..., dict[str, object]]], monkeypatch: pytest.MonkeyPatch, get_test_data: Callable[[str], Path],
    tmp_path: Path,
) -> None:
    '''db_update MUST only parse the local copy of a database that is not fetchable, and lookups MUST report a missing copy.'''
    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        raise AssertionError('fetched a database that is not fetchable')

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    monkeypatch.setattr(LibretroDatabasePlugin, 'DB_INFO', dataclasses.replace(LibretroDatabasePlugin.DB_INFO, fetchable=False))
    data = base64.b64encode(get_test_data('synthetic.sms').read_bytes()).decode('ascii')

    with pytest.raises(ToolError, match='No local copy of the libretro database'):
        tools['lr_lookup'](data=data, filename='game.sms')

    (tmp_path / 'lr_db').mkdir()
    (tmp_path / 'lr_db' / 'A.rdb').write_bytes(_make_rdb('A'))
    assert tools['db_update'](db_id='libretro')['result'] == {
        'database': 'libretro', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': [],
    }


def test_lr_lookup_database_errors(
    tools: dict[str, Callable[..., dict[str, object]]], monkeypatch: pytest.MonkeyPatch, get_test_data: Callable[[str], Path],
    tmp_path: Path,
) -> None:
    '''lr_lookup MUST report databases that cannot be parsed or loaded as tool errors.'''
    data = base64.b64encode(get_test_data('synthetic.sms').read_bytes()).decode('ascii')
    (tmp_path / 'lr_db').mkdir()
    (tmp_path / 'lr_db' / 'A.rdb').write_bytes(_make_rdb('A'))

    def fail(self: LibretroDatabasePlugin, *args: object, **kwargs: object) -> None:
        raise OSError('synthetic parse failure')

    with monkeypatch.context() as patch:
        patch.setattr(LibretroDatabasePlugin, 'populate', fail)
        with pytest.raises(ToolError, match='Could not load the libretro database: synthetic parse failure'):
            tools['lr_lookup'](data=data, filename='game.sms')

    with monkeypatch.context() as patch:
        patch.setattr(LibretroDatabasePlugin, 'collection', property(lambda self: None))
        with pytest.raises(ToolError, match='could not be parsed'):
            tools['lr_lookup'](data=data, filename='game.sms')


def test_lr_lookup_unrecognized_file(tools: dict[str, Callable[..., dict[str, object]]], tmp_path: Path) -> None:
    '''Libretro lookup MUST reject unknown inputs even when the raw fallback is enabled for ROM info.'''
    (tmp_path / 'lr_db').mkdir()
    (tmp_path / 'lr_db' / 'A.rdb').write_bytes(_make_rdb('A'))
    data = base64.b64encode(b'raw data').decode('ascii')
    with pytest.raises(ToolError, match='Could not determine format'):
        tools['lr_lookup'](data=data, filename='unknown')


@pytest.mark.parametrize('tool', ('lr_lookup', 'dat_match'))
def test_database_lookup_reuses_connections(
    tools: dict[str, Callable[..., dict[str, object]]], get_test_data: Callable[[str], Path], tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch, tool: str,
) -> None:
    '''Lookups in managed databases MUST reuse the connections to their match indexes across calls.'''
    import sqlite3
    import zlib

    from unittest.mock import Mock

    rom = get_test_data('synthetic.sms').read_bytes()
    packer = cast('_Packer', import_module('msgpack'))
    body = packer.packb({'name': 'Synthetic Game', 'crc': zlib.crc32(rom).to_bytes(4, 'big')}) + packer.packb(None)
    (tmp_path / 'lr_db').mkdir()
    (tmp_path / 'lr_db' / 'Sega - Master System.rdb').write_bytes(
        b'RARCHDB\0' + (0x10 + len(body)).to_bytes(8, 'big') + body + packer.packb({'count': 1}),
    )
    data = base64.b64encode(rom).decode('ascii')
    kwargs = {} if tool == 'lr_lookup' else {'db_ids': ['libretro']}
    # The first call parses the database, which writes its match index.
    tools[tool](data=data, filename='game.sms', **kwargs)
    connect = Mock(wraps=sqlite3.connect)
    monkeypatch.setattr(sqlite3, 'connect', connect)

    for _ in range(3):
        result = cast('dict[str, object]', tools[tool](data=data, filename='game.sms', **kwargs)['result'])
        assert [match['entry'] for match in cast('list[dict[str, object]]', result['matches'])] == ['Synthetic Game']

    connect.assert_not_called()


def test_dat_match_db_ids(tools: dict[str, Callable[..., dict[str, object]]], get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''dat_match MUST match against managed databases given by ID, and reject them together with a submitted DAT.'''
    import zlib

    rom = get_test_data('synthetic.sms').read_bytes()
    packer = cast('_Packer', import_module('msgpack'))
    body = packer.packb({'name': 'Synthetic Game', 'crc': zlib.crc32(rom).to_bytes(4, 'big')}) + packer.packb(None)
    (tmp_path / 'lr_db').mkdir()
    (tmp_path / 'lr_db' / 'Sega - Master System.rdb').write_bytes(
        b'RARCHDB\0' + (0x10 + len(body)).to_bytes(8, 'big') + body + packer.packb({'count': 1}),
    )
    data = base64.b64encode(rom).decode('ascii')

    # The second call uses the parsed data of the first.
    for _ in range(2):
        call = tools['dat_match'](data=data, filename='game.sms', db_ids=['libretro', 'libretro'])
        result = cast('dict[str, object]', call['result'])
        assert [match['entry'] for match in cast('list[dict[str, object]]', result['matches'])] == ['Synthetic Game']
        assert result['warnings'] == []

    call = tools['dat_match'](data=data, filename='game.sms', db_ids=['libretro'], match_hashes=['sha512'])
    result = cast('dict[str, object]', call['result'])
    assert [match['kind'] for match in cast('list[dict[str, object]]', result['matches'])] == ['IDENTIFIER']
    assert len(cast('list[str]', result['warnings'])) == 1

    with pytest.raises(ToolError, match='db_ids cannot be given together with dat_data'):
        tools['dat_match'](data=data, filename='game.sms', dat_data=data, dat_filename='x.dat', db_ids=['libretro'])

    with pytest.raises(ToolError, match='Unknown database'):
        tools['dat_match'](data=data, filename='game.sms', db_ids=['missing'])


def test_db_status_export_clean(tools: dict[str, Callable[..., dict[str, object]]], tmp_path: Path) -> None:
    '''Report managed DAT sizes, export the sources, and clean the downloaded copy.'''
    plugin = cast('LibretroDatabasePlugin', database_plugin('libretro'))
    payload = _make_rdb('Example')
    (fetched_files_path(plugin) / 'Example.rdb').write_bytes(payload)
    status = cast('dict[str, object]', tools['db_status'](db_id='libretro')['result'])
    assert status['dat_size'] == len(payload)
    assert status['parsed_size'] == 0
    destination = tmp_path / 'exported'
    assert tools['db_export'](db_id='libretro', destination=str(destination))['result'] == {
        'database': 'libretro', 'path': str(destination), 'files': 1,
    }
    assert (destination / 'Example.rdb').read_bytes() == payload
    assert tools['db_clean'](db_id='libretro', parsed=True)['result'] == {'database': 'libretro', 'parsed': True}
    assert not (fetched_files_path(plugin) / 'Example.rdb').exists()



def test_db_status_without_local_files(tmp_path: Path, database_manager: object) -> None:
    '''Without local files, db_status MUST leave out server paths and show parse errors relative to the fetched files.'''
    config = Config.model_validate({
        'version': 1, 'concurrency': IN_PROCESS, 'state-dir': str(tmp_path / 'state'), 'mcp': {'local-files': False},
    })
    load_plugin_modules(config)
    tools = create_tools(config)
    plugin = cast('LibretroDatabasePlugin', database_plugin('libretro'))
    (fetched_files_path(plugin) / 'Example.rdb').write_bytes(_make_rdb('Example'))
    status = cast('dict[str, object]', tools['db_status'](db_id='libretro')['result'])
    assert not {'fetch_path', 'parsed_path', 'sources'} & status.keys()
    assert status['dat_size'] == (fetched_files_path(plugin) / 'Example.rdb').stat().st_size
    assert str(tmp_path) not in repr(status)


def test_relative_paths(tmp_path: Path) -> None:
    '''relative_paths() MUST show paths beneath the root relative to it, and the root as its name.'''
    from frit.frontend.mcp._worker import relative_paths

    root = tmp_path / 'root'
    inner = root / 'sub' / 'a.dat'
    value = {'errors': [{'path': str(inner), 'error': f'{inner}: bad'}, {'path': str(root), 'error': f'{root} failed'}], 'path': 'other'}
    assert relative_paths(value, root) == {
        'errors': [{'path': f'sub{os.sep}a.dat', 'error': f'sub{os.sep}a.dat: bad'}, {'path': 'root', 'error': 'root failed'}],
        'path': 'other',
    }


@pytest.fixture
def parallel_tools(tmp_path: Path, database_manager: object) -> dict[str, Callable[..., dict[str, object]]]:
    '''Tools for a configuration with local copies of the libretro and redump databases and four reader threads.'''
    (tmp_path / 'lr_db').mkdir()
    (tmp_path / 'lr_db' / 'A.rdb').write_bytes(_make_rdb('A'))
    (tmp_path / 'redump').mkdir()
    (tmp_path / 'redump' / 'Alpha.dat').write_text('''<datafile><header><name>Alpha</name><description>Alpha</description></header>
<game name="Sample"><description>Sample</description><rom name="sample.bin" size="1" crc="d202ef8d"/></game>
</datafile>''')
    config = Config.model_validate({
        'version': 1,
        'concurrency': {'workers': 0, 'readers': 4},
        'state-dir': str(tmp_path / 'state'),
        'plugins': {'frit.core.dat.databases': {
            'libretro': {'discover_paths': [str(tmp_path / 'lr_db')]},
            'redump': {'discover_paths': [str(tmp_path / 'redump')]},
        }},
    })
    load_plugin_modules(config)
    return create_tools(config)


def test_db_tools_several_databases(
    parallel_tools: dict[str, Callable[..., dict[str, object]]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    '''Database tools given a list of IDs MUST run on them at once and key the results by ID, with errors for failures.'''
    from threading import Barrier

    from frit.core.dat.plugin import DatabasePlugin

    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        (target / 'A.rdb').write_bytes(_make_rdb('A'))
        return tuple(target.rglob('*.rdb'))

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    tools = parallel_tools
    barrier = Barrier(2, timeout=10)
    original = DatabasePlugin.status

    def status(self: DatabasePlugin[Any], *, paths: bool = False) -> dict[str, object]:
        barrier.wait()
        return original(self, paths=paths)

    with monkeypatch.context() as patch:
        patch.setattr(DatabasePlugin, 'status', status)
        report = cast('dict[str, dict[str, object]]', tools['db_status'](db_id=['redump', 'libretro', 'redump'])['result'])
    assert list(report) == ['redump', 'libretro']
    assert report['libretro']['format'] == 'libretro-rdb'

    result = cast('dict[str, dict[str, object]]', tools['db_update'](db_id=['libretro', 'redump', 'missing'])['result'])
    assert result['libretro'] == {'database': 'libretro', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': []}
    assert result['redump'] == {'database': 'redump', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': []}
    assert 'Unknown database' in str(result['missing']['error'])

    destination = tmp_path / 'exported'
    assert tools['db_export'](db_id=['libretro', 'redump'], destination=str(destination))['result'] == {
        'libretro': {'database': 'libretro', 'path': str(destination / 'libretro'), 'files': 1},
        'redump': {'database': 'redump', 'path': str(destination / 'redump'), 'files': 1},
    }
    archives = cast('dict[str, dict[str, object]]', tools['db_export'](
        db_id=['libretro', 'retroachievements'], destination=str(destination), archive_format='zip',
    )['result'])
    assert archives['libretro'] == {'database': 'libretro', 'path': str(destination / 'libretro.zip'), 'files': 1}
    assert 'does not support exporting' in str(archives['retroachievements']['error'])

    with pytest.raises(ToolError, match='Specify destination'):
        tools['db_export'](db_id=['libretro'], archive_format='zip')
    with pytest.raises(ToolError, match='Cannot create the directory'):
        tools['db_export'](db_id=['libretro'], destination=str(destination / 'libretro.zip'))

    assert tools['db_clean'](db_id=['libretro', 'redump'], parsed=True)['result'] == {
        'libretro': {'database': 'libretro', 'parsed': True},
        'redump': {'database': 'redump', 'parsed': True},
    }
    with pytest.raises(ToolError, match='at least one database ID'):
        tools['db_clean'](db_id=[])


def test_dat_match_several_db_ids(parallel_tools: dict[str, Callable[..., dict[str, object]]], get_test_data: Callable[[str], Path]) -> None:
    '''dat_match MUST load several managed databases, and fail if any of them cannot be loaded.'''
    data = base64.b64encode(get_test_data('synthetic.sms').read_bytes()).decode('ascii')
    result = cast('dict[str, object]', parallel_tools['dat_match'](data=data, filename='game.sms', db_ids=['libretro', 'redump'])['result'])
    assert result['matched'] is False

    with pytest.raises(ToolError, match='Unknown database'):
        parallel_tools['dat_match'](data=data, filename='game.sms', db_ids=['redump', 'missing'])


def test_implicit_parse_failures(
    tools: dict[str, Callable[..., dict[str, object]]], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    '''Implicit parsing MUST keep using the previous data if no file can be parsed, and warn about it and incomplete data.'''
    from frit.frontend.mcp.tools._context import _database_collection

    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        (target / 'Good.rdb').write_bytes(_make_rdb('Good'))
        return tuple(target.rglob('*.rdb'))

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    tools['db_update'](db_id='libretro')
    plugin = database_plugin('libretro')
    good = fetched_files_path(plugin) / 'Good.rdb'
    good.write_bytes(b'RARCHDB\0' + bytes(8))
    os.utime(good, ns=(1, 1))

    assert [database.name for database in _database_collection('libretro')] == ['Good']
    assert 'previously parsed data is used' in caplog.text

    (fetched_files_path(plugin) / 'Other.rdb').write_bytes(_make_rdb('Other'))
    caplog.clear()
    assert [database.name for database in _database_collection('libretro')] == ['Other']
    assert 'is incomplete, as 1 of its files could not be parsed' in caplog.text

    (fetched_files_path(plugin) / 'Other.rdb').unlink()
    plugin.clean(parsed=True)
    good = fetched_files_path(plugin) / 'Good.rdb'
    good.write_bytes(b'RARCHDB\0' + bytes(8))

    with pytest.raises(ToolError, match=r'could not be parsed \(None of the files'):
        _database_collection('libretro')

    def fetch_bad(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        (target / 'Good.rdb').write_bytes(b'RARCHDB\0' + bytes(8))
        return tuple(target.rglob('*.rdb'))

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch_bad)

    with pytest.raises(ToolError, match='Updating the libretro database failed: None of the files'):
        tools['db_update'](db_id='libretro', force=True)
