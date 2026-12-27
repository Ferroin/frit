# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.plugin.'''

import gc
import json
import os
import shutil
import sys
import threading

from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, cast

import pytest

from frit.core.dat import plugin as dbplugin
from frit.core.dat.plugin import (
    MANIFEST,
    DatabaseConfigError,
    DatabaseError,
    DatabaseParseError,
    DatabasePlugin,
    DatabasePluginConfig,
    FetchOptions,
    ProgressUnit,
    copy_sources,
    database_plugin,
    database_plugins,
)
from frit.core.filelock import FileLock
from frit.core.plugin import PLUGIN_API_VERSION, FritPlugin, PluginException, PluginKind, PluginManager
from frit.core.util import path_fingerprint
lazy import frit.core.dat.plugin as plugin_module

lazy from frit.core.types.warnings import PluginWarning
lazy from frit.core.util import open_shared
lazy from tests.helpers import require_hard_links, require_symlinks, wait_for_new_timestamp

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Self

    from frit.core.dat.base import FileDatabase
    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.formats.frit_cache import DATCache
    from frit.core.dat.plugin import FetchProgress

_MODNAME = 'tests_db_plugins'


def _db(name: str, *crcs: str) -> str:
    items = '\n'.join(f'entry|{name} {n}|||\nitem|{name} {n}.bin|4|crc32={crc}|||' for n, crc in enumerate(crcs))
    return f'FRITTESTDB\nname={name}\n{items}\n'


class _Step:
    __slots__ = ('events',)

    def __init__(self: Self) -> None:
        self.events: list[tuple[str, int, int | None]] = []

    def advance(self: Self, count: int = 1, /) -> None:
        self.events.append(('advance', count, None))

    def update(self: Self, completed: int, total: int | None, /) -> None:
        self.events.append(('update', completed, total))


class _TestDatabase(
    DatabasePlugin, name='Test database', db_id='test-db', description='A test database', dat_format='frit-test-db',
    homepage='https://example.invalid/',
):
    '''Writes the files given as `fetch_files` of the class when fetched.'''
    __slots__ = ()

    fetch_files: dict[str, str] = {}
    fetches: list[FetchOptions] = []

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        type(self).fetches.append(options)
        step = progress('Writing', len(self.fetch_files), ProgressUnit.ITEMS) if progress is not None else None
        with step if step is not None else contextmanager(lambda: iter((None,)))() as current:
            for name, data in self.fetch_files.items():
                (target / name).write_text(data)
                if current is not None:
                    current.advance(1)

    def _default_discover_paths(self: Self) -> tuple[Path, ...]:
        return (Path('/nonexistent/default'),)

    def _discover(self: Self) -> tuple[Path, ...]:
        return tuple(path for path in self.discover_paths if path.exists())


def _generations(plugin: _TestDatabase) -> list[Path]:
    return [p for p in plugin.parsed_path.iterdir() if p.is_dir()]


def _state(plugin: _TestDatabase) -> tuple[bool, bool, bool, bool]:
    return plugin.fetched, plugin.populated, plugin.needs_update, plugin.collection is not None


@pytest.fixture
def plugin(tmp_path: Path, test_format: type[FileDatabase], monkeypatch: pytest.MonkeyPatch) -> _TestDatabase:
    monkeypatch.setattr(_TestDatabase, 'fetch_files', {'a.testdb': _db('A', 'aaaaaaaa'), 'b.testdb': _db('B', 'bbbbbbbb')})
    monkeypatch.setattr(_TestDatabase, 'fetches', [])
    return _TestDatabase(DatabasePluginConfig(state_dir=tmp_path / 'state'))


def test_metadata() -> None:
    '''The class parameters MUST be recorded in DB_INFO.'''
    info = _TestDatabase.DB_INFO
    assert (info.db_id, info.description, info.dat_format, info.homepage, info.remote, info.exportable, info.fetchable) == (
        'test-db', 'A test database', 'frit-test-db', 'https://example.invalid/', False, True, True,
    )
    assert _TestDatabase.META.config is DatabasePluginConfig


@pytest.mark.parametrize('params', [
    {'db_id': 'x'},
    {'db_id': 'Bad ID', 'description': 'd', 'dat_format': 'f', 'homepage': 'h'},
    {'db_id': 'x', 'description': '', 'dat_format': 'f', 'homepage': 'h'},
])
def test_invalid_class_parameters(params: dict[str, str]) -> None:
    '''Database metadata MUST be complete and valid.'''
    with pytest.raises(PluginException):
        type('Bad', (DatabasePlugin,), {'__slots__': (), '_fetch': lambda *a: None}, name='Bad', **params)


def test_reserved_database_id() -> None:
    '''The database ID all must be reserved for selecting every database.'''
    with pytest.raises(PluginException, match='reserved'):
        type('Bad', (_TestDatabase,), {'__slots__': ()}, name='Bad', db_id='all', description='d', dat_format='f', homepage='h')


def test_missing_class_parameters() -> None:
    '''Named database plugins MUST give database metadata, unless they inherit it.'''
    with pytest.raises(PluginException):
        type('Bad', (DatabasePlugin,), {'__slots__': ()}, name='Bad')

    inherited = cast('type[_TestDatabase]', type('Sub', (_TestDatabase,), {'__slots__': ()}, name='Sub'))
    assert inherited.DB_INFO is _TestDatabase.DB_INFO


def _local_only(**namespace: object) -> type[DatabasePlugin[Any]]:
    return cast('type[DatabasePlugin[Any]]', type(
        'LocalOnly', (DatabasePlugin,), {'__slots__': ()} | namespace, name='Local only', db_id='local-only', description='d',
        dat_format='frit-test-db', homepage='h', fetchable=False,
    ))


def test_fetch_requirements() -> None:
    '''Plugins MUST implement _fetch() exactly when fetchable, and local-only plugins MUST implement _discover().'''
    with pytest.raises(PluginException, match='must implement _fetch'):
        type('Bad', (DatabasePlugin,), {'__slots__': ()}, name='Bad', db_id='x', description='d', dat_format='f', homepage='h')

    with pytest.raises(PluginException, match='must implement _fetch'):
        _local_only(_fetch=lambda *a: None, _discover=lambda self: ())

    with pytest.raises(PluginException, match='must implement _discover'):
        _local_only()


def test_local_only(tmp_path: Path, test_format: type[FileDatabase]) -> None:
    '''A plugin that is not fetchable MUST refuse to fetch, and MUST parse the local copy it discovers.'''
    local = tmp_path / 'local.testdb'
    local.write_text(_db('L', 'cccccccc'))
    cls = _local_only(_discover=lambda self: tuple(path for path in self.discover_paths if path.exists()))
    instance = cls(DatabasePluginConfig(state_dir=tmp_path / 'state', discover_paths=(local,)))
    assert not cls.DB_INFO.fetchable
    assert instance.status()['fetchable'] is False

    with pytest.raises(DatabaseError, match='cannot be fetched'):
        instance.fetch()

    with pytest.raises(NotImplementedError):
        instance._fetch(tmp_path, None, FetchOptions())

    assert instance.sources() == (local,)
    assert instance.populate().databases == 1


def test_match_options() -> None:
    '''Databases MUST reject match values by default, and MUST accept no values.'''
    assert _TestDatabase.match_options(()) == {}

    with pytest.raises(DatabaseConfigError, match='does not support match values'):
        _TestDatabase.match_options(('*',))


def test_config_must_subclass_base() -> None:
    '''Database plugin configuration MUST subclass DatabasePluginConfig.'''
    @dataclass(frozen=True, kw_only=True, slots=True)
    class Other:
        value: int = 0

    with pytest.raises(PluginException):
        type('Bad', (DatabasePlugin,), {'__slots__': ()}, name='Bad', config=Other, db_id='x', description='d', dat_format='f',
             homepage='h')


def test_config_validation(tmp_path: Path) -> None:
    '''Configuration values MUST be converted to paths, and invalid values rejected.'''
    config = DatabasePluginConfig(**cast('dict[str, Any]', {'state_dir': str(tmp_path), 'discover_paths': [str(tmp_path)]}))
    assert config.state_dir == tmp_path
    assert config.discover_paths == (tmp_path,)

    assert DatabasePluginConfig(mem_entries=1).mem_entries == 1

    for bad in ({'state_dir': 1}, {'source_url': 1}, {'discover_paths': 'x'}, {'discover_paths': [1]}, {'mem_entries': '1'},
                {'mem_entries': True}):
        with pytest.raises(TypeError):
            DatabasePluginConfig(**cast('dict[str, Any]', bad))

    for value in (0, -1):
        with pytest.raises(ValueError, match='at least 1'):
            DatabasePluginConfig(mem_entries=value)


@pytest.mark.parametrize('mem_entries', (None, 3))
def test_collection_mem_entries(tmp_path: Path, test_format: type[FileDatabase], monkeypatch: pytest.MonkeyPatch,
                                mem_entries: int | None) -> None:
    '''The caches of a parsed collection MUST keep the configured number of chunks in memory, or the default if none is set.'''
    from frit.core.dat.formats.frit_cache import DEFAULT_MEM_ENTRIES

    monkeypatch.setattr(_TestDatabase, 'fetch_files', {'a.testdb': _db('A', 'aaaaaaaa')})
    monkeypatch.setattr(_TestDatabase, 'fetches', [])
    plugin = _TestDatabase(DatabasePluginConfig(state_dir=tmp_path / 'state', mem_entries=mem_entries))
    plugin.fetch()
    plugin.populate()
    collection = plugin.collection
    assert collection is not None
    expected = DEFAULT_MEM_ENTRIES if mem_entries is None else mem_entries
    assert [cast('Any', database).mem_entries for database in collection] == [expected]


def test_paths(plugin: _TestDatabase, tmp_path: Path) -> None:
    '''The data of the database MUST be kept under its ID in the state directory.'''
    assert plugin.fetch_path == tmp_path / 'state' / 'test-db' / 'dats'
    assert plugin.parsed_path == tmp_path / 'state' / 'test-db' / 'parsed'
    assert plugin.plugin_provides_databases
    assert plugin.source_url is None
    assert plugin.discover_paths == (Path('/nonexistent/default'),)
    assert DatabasePlugin._default_discover_paths(plugin) == ()
    assert DatabasePlugin._discover(plugin) == ()


def test_no_state_dir() -> None:
    '''Using the database without a state directory MUST raise DatabaseConfigError.'''
    plugin = _TestDatabase(DatabasePluginConfig())

    with pytest.raises(DatabaseConfigError):
        plugin.fetch_path


def test_fetch_and_populate(plugin: _TestDatabase) -> None:
    '''Fetched files MUST be parsed into a collection, and populating again MUST do nothing while they are unchanged.'''
    assert _state(plugin) == (False, False, False, False)

    steps: list[tuple[str, int | None, ProgressUnit, _Step]] = []

    @contextmanager
    def progress(label: str, total: int | None, unit: ProgressUnit) -> Iterator[_Step]:
        step = _Step()
        steps.append((label, total, unit, step))
        yield step

    plugin.fetch(progress, FetchOptions(force=True))
    assert plugin.fetches == [FetchOptions(force=True)]
    assert [(label, total, unit, step.events) for label, total, unit, step in steps] == [
        ('Writing', 2, ProgressUnit.ITEMS, [('advance', 1, None), ('advance', 1, None)]),
    ]
    assert _state(plugin)[:3] == (True, False, True)

    reports: list[tuple[int, int]] = []
    result = plugin.populate(lambda done, total: reports.append((done, total)))
    assert result.updated and result.databases == 2 and result.errors == ()
    assert reports == [(0, 2), (1, 2), (2, 2)]
    assert _state(plugin) == (True, True, False, True)

    collection = plugin.collection
    assert collection is not None and plugin.collection is collection
    assert sorted(db.name for db in collection) == ['A', 'B']

    assert not plugin.populate().updated
    assert plugin.collection is collection
    assert plugin.populate(force=True).updated
    assert plugin.collection is not collection


def test_clean(plugin: _TestDatabase) -> None:
    '''Cleaning MUST preserve active readers and allow later removal of their generations.'''
    plugin.clean(parsed=True)
    plugin.fetch()
    plugin.populate()
    generation, = _generations(plugin)
    collection = plugin.collection
    assert collection is not None

    plugin.clean()
    assert not plugin.fetch_path.exists()
    assert _state(plugin) == (False, True, False, True)
    assert plugin.collection is collection

    plugin.clean(parsed=True)
    assert _state(plugin) == (False, False, False, False)
    assert generation.is_dir()
    assert sum(len(db) for db in collection) == 2

    del collection
    gc.collect()
    plugin.clean(parsed=True)
    assert _generations(plugin) == []
    assert not generation.with_suffix('.lock').exists()


def test_needs_update_after_change(plugin: _TestDatabase) -> None:
    '''Changing, adding, or removing a source file MUST require an update, and old generations MUST be removed once unread.'''
    plugin.fetch()
    plugin.populate()
    first = plugin.collection
    assert first is not None

    target = plugin.fetch_path / 'a.testdb'
    target.write_text(_db('A', 'aaaaaaaa', 'cccccccc'))
    os.utime(target, ns=(1, 1))
    assert plugin.needs_update

    plugin.populate()
    # The first collection still reads its generation, so it is kept.
    assert len(_generations(plugin)) == 2
    assert sum(len(db) for db in first) == 2

    second = plugin.collection
    assert second is not None and second is not first
    assert sum(len(db) for db in second) == 3

    del first
    gc.collect()
    (plugin.fetch_path / 'b.testdb').unlink()
    assert plugin.needs_update
    plugin.populate()
    assert len(_generations(plugin)) == 2
    assert [db.name for db in plugin.collection or ()] == ['A']

    # The collection cached by the plugin keeps its generation until the next populate replaces it.
    del second
    gc.collect()
    plugin.populate(force=True)
    assert len(_generations(plugin)) == 2
    gc.collect()
    plugin.populate(force=True)
    assert len(_generations(plugin)) == 1

    assert plugin.collection is not None
    plugin.plugin_unload()
    gc.collect()
    plugin.populate(force=True)
    assert len(_generations(plugin)) == 1


def test_discover(plugin: _TestDatabase, tmp_path: Path) -> None:
    '''Discovered files MUST be used when nothing was fetched, and fetched files MUST take precedence.'''
    local = tmp_path / 'local'
    local.mkdir()
    (local / 'c.testdb').write_text(_db('C', 'cccccccc'))
    discovering = _TestDatabase(DatabasePluginConfig(state_dir=tmp_path / 'state', discover_paths=(local, tmp_path / 'missing')))

    assert discovering.sources() == (local,)
    assert discovering.fetched
    discovering.populate()
    assert [db.name for db in discovering.collection or ()] == ['C']

    discovering.fetch()
    assert discovering.sources() == (discovering.fetch_path,)
    assert discovering.needs_update


def test_parse_paths(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Only the paths returned by _parse_paths() MUST be parsed, while every source file MUST still be tracked.'''
    plugin.fetch()
    assert DatabasePlugin._parse_paths(plugin, plugin.sources()) == (plugin.fetch_path,)

    monkeypatch.setattr(_TestDatabase, '_parse_paths', lambda self, sources: tuple(s / 'b.testdb' for s in sources), raising=False)
    plugin.populate()
    assert [db.name for db in plugin.collection or ()] == ['B']

    # The rewrite keeps the size of the file, so only its modification time changes.
    wait_for_new_timestamp(plugin.fetch_path / 'a.testdb')
    (plugin.fetch_path / 'a.testdb').write_text(_db('A', 'aaaaaaab'))
    assert plugin.needs_update


def test_parse_sources(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files generated by _parse_sources() MUST be parsed, and MUST be kept until the parsed data has been written.'''
    plugin.fetch()
    generated = plugin.state_path / 'generated.testdb'
    events: list[str] = []
    real = dbplugin.write_cache

    def write(*args: Any, **kwargs: Any) -> None:
        events.append(f'write {generated.exists()}')
        real(*args, **kwargs)

    @contextmanager
    def parse_sources(self: _TestDatabase, sources: tuple[Path, ...], /) -> Iterator[tuple[Path, ...]]:
        generated.write_text(_db('G', 'dddddddd'))
        try:
            yield (generated,)
        finally:
            generated.unlink()
            events.append('removed')

    monkeypatch.setattr(dbplugin, 'write_cache', write)
    monkeypatch.setattr(_TestDatabase, '_parse_sources', parse_sources)
    assert plugin.populate().databases == 1
    assert events == ['write True', 'removed']
    assert [db.name for db in plugin.collection or ()] == ['G']


def test_source_key(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A change of the key returned by _source_key() MUST make the parsed data out of date.'''
    plugin.fetch()
    assert DatabasePlugin._source_key(plugin, plugin.sources()) is None
    key = 'one'
    monkeypatch.setattr(_TestDatabase, '_source_key', lambda self, sources: key, raising=False)
    assert plugin.populate().updated
    assert json.loads((plugin.parsed_path / MANIFEST).read_bytes())['source_key'] == 'one'
    assert plugin.status()['needs_update'] is False
    assert plugin.populate().updated is False

    key = 'two'
    assert plugin.needs_update
    assert plugin.populate().updated


def test_export_generated(plugin: _TestDatabase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files generated by _export_sources() MUST be exported in place of the sources, and removed afterwards.'''
    plugin.fetch()
    generated = tmp_path / 'generated'

    @contextmanager
    def export_sources(self: _TestDatabase, sources: tuple[Path, ...], /) -> Iterator[tuple[Path, ...]]:
        generated.mkdir()
        (generated / 'out.testdb').write_text(_db('G', 'dddddddd'))
        try:
            yield (generated,)
        finally:
            (generated / 'out.testdb').unlink()

    monkeypatch.setattr(_TestDatabase, '_export_sources', export_sources)
    assert plugin.export(tmp_path / 'out') == 1
    assert [p.name for p in (tmp_path / 'out').iterdir()] == ['out.testdb']
    assert list(generated.iterdir()) == []


def test_populate_without_sources(plugin: _TestDatabase) -> None:
    '''Populating without source files MUST raise DatabaseError.'''
    with pytest.raises(DatabaseError):
        plugin.populate()


def test_populate_failure_keeps_old_data(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failed populate MUST leave the previous parsed data in place and remove its partial generation.'''
    plugin.fetch()
    plugin.populate()
    before = sorted(p.name for p in plugin.parsed_path.iterdir())

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError('disk full')

    monkeypatch.setattr(dbplugin, 'write_cache', fail)
    with pytest.raises(OSError, match='disk full'):
        plugin.populate(force=True)

    assert sorted(p.name for p in plugin.parsed_path.iterdir() if not p.name.endswith('.lock')) == [
        name for name in before if not name.endswith('.lock')
    ]
    assert plugin.populated


def _failing_write_cache(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    '''Make writing the cache of the databases named `names`, or of every database if none are given, raise ValueError.'''
    real = dbplugin.write_cache

    def write(database: Any, path: Path, **kwargs: Any) -> None:
        if not names or database.name in names:
            raise ValueError('cannot write')

        real(database, path, **kwargs)

    monkeypatch.setattr(dbplugin, 'write_cache', write)


def test_populate_parse_failure_keeps_old_data(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A populate that cannot parse any database MUST keep the previous parsed data, and MUST be retried by the next populate.'''
    plugin.fetch()
    plugin.populate()
    manifest = (plugin.parsed_path / MANIFEST).read_bytes()
    generations = _generations(plugin)
    monkeypatch.setitem(_TestDatabase.fetch_files, 'a.testdb', _db('A', 'cccccccc'))
    # The fetched file keeps its size, so only its modification time shows the change.
    wait_for_new_timestamp(plugin.fetch_path / 'a.testdb')
    plugin.fetch()
    with pytest.MonkeyPatch.context() as patch, pytest.raises(DatabaseParseError, match='None of the files') as info:
        _failing_write_cache(patch)
        plugin.populate()

    assert len(info.value.errors) == 2
    assert (plugin.parsed_path / MANIFEST).read_bytes() == manifest
    assert _generations(plugin) == generations
    assert _state(plugin) == (True, True, True, True)
    assert sorted(len(database) for database in plugin.collection or ()) == [1, 1]

    result = plugin.populate()
    assert result.updated
    assert result.databases == 2
    assert not plugin.needs_update


def test_populate_parse_failure_without_old_data(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A first populate that cannot parse any database MUST publish nothing.'''
    plugin.fetch()
    _failing_write_cache(monkeypatch)

    with pytest.raises(DatabaseParseError):
        plugin.populate()

    assert not plugin.populated
    assert plugin.collection is None
    assert _generations(plugin) == []


def test_populate_incomplete(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Parsed data missing databases that failed MUST be published and marked incomplete, and parsed again by every populate.'''
    plugin.fetch()

    with pytest.MonkeyPatch.context() as patch:
        _failing_write_cache(patch, 'B')
        result = plugin.populate()

    assert (result.updated, result.databases, result.incomplete, len(result.errors)) == (True, 1, True, 1)
    assert plugin.incomplete
    assert [error.path.name for error in plugin.parse_errors] == [result.errors[0].path.name]
    assert str(plugin.parse_errors[0].error) == 'cannot write'
    assert not plugin.needs_update
    status = plugin.status(paths=True)
    assert status['incomplete'] is True
    assert status['parse_errors'] == [{'path': str(result.errors[0].path), 'error': 'cannot write'}]
    assert [len(database) for database in plugin.collection or ()] == [1]

    reopened = _TestDatabase(plugin.config)
    assert reopened.incomplete
    assert len(reopened.parse_errors) == 1

    retried = reopened.populate()
    assert (retried.updated, retried.databases, retried.incomplete, retried.errors) == (True, 2, False, ())
    assert reopened.status(paths=True)['parse_errors'] == []
    assert not cast('bool', reopened.status()['incomplete'])
    assert reopened.populate().updated is False


def test_populate_complete_manifest_without_flags(plugin: _TestDatabase) -> None:
    '''Manifests written without the incomplete flag MUST describe complete parsed data.'''
    plugin.fetch()
    plugin.populate()
    manifest = json.loads((plugin.parsed_path / MANIFEST).read_bytes())
    assert manifest['incomplete'] is False
    del manifest['incomplete'], manifest['errors']
    (plugin.parsed_path / MANIFEST).write_text(json.dumps(manifest))
    assert plugin.populated
    assert not plugin.incomplete
    assert plugin.populate().updated is False

    manifest['incomplete'] = 'yes'
    (plugin.parsed_path / MANIFEST).write_text(json.dumps(manifest))
    assert not plugin.populated


def _stale(plugin: DatabasePlugin[Any]) -> bool:
    '''Return needs_update, through a call so that type checkers do not narrow it between assertions.'''
    return plugin.needs_update


def test_manifest_dependencies(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Files outside the sources that databases were read from MUST be recorded, and manifests without them MUST be out of date.'''
    outside = tmp_path / 'outside.txt'
    outside.write_text('one')
    inside_path = plugin.fetch_path / 'a.testdb'
    real = dbplugin.write_cache

    def write(database: Any, path: Path, **kwargs: Any) -> None:
        real(database, path, **kwargs)
        # The test format reads no other files, so the dependencies of a format that does are given here.
        object.__setattr__(database, '_dependencies', ((outside, path_fingerprint(outside)), (inside_path, path_fingerprint(inside_path))))

    monkeypatch.setattr(dbplugin, 'write_cache', write)
    plugin.fetch()

    from frit.core.dat.base import FileDatabase

    monkeypatch.setattr(FileDatabase, 'dependencies', property(lambda self: getattr(self, '_dependencies', ())))
    plugin.populate()
    manifest = json.loads((plugin.parsed_path / MANIFEST).read_bytes())
    assert [path for path, _ in manifest['dependencies']] == [str(outside)]
    assert not _stale(plugin)

    outside.write_text('changed')
    os.utime(outside, ns=(1, 1))
    assert _stale(plugin)
    plugin.populate()
    assert not _stale(plugin)

    manifest = json.loads((plugin.parsed_path / MANIFEST).read_bytes())
    del manifest['dependencies']
    (plugin.parsed_path / MANIFEST).write_text(json.dumps(manifest))
    assert plugin.populated
    assert _stale(plugin)
    assert plugin.populate().updated


def test_file_names(plugin: _TestDatabase) -> None:
    '''The names of the parsed files MUST be recorded, and parsed data without them MUST be out of date, but still usable.'''
    plugin.fetch()
    plugin.populate()
    collection = plugin.collection
    assert collection is not None
    sources = [cast('DATCache', database).source for database in collection]
    assert {source['file_name'] for source in sources if source is not None} == set(_TestDatabase.fetch_files)
    assert not _stale(plugin)

    manifest = json.loads((plugin.parsed_path / MANIFEST).read_bytes())
    for value in (None, 'yes'):
        changed = {key: item for key, item in manifest.items() if key != 'file_names'} | ({} if value is None else {'file_names': value})
        (plugin.parsed_path / MANIFEST).write_text(json.dumps(changed))
        assert plugin.populated is (value is None)
        assert _stale(plugin)
    assert plugin.populate().updated
    assert not _stale(plugin)


def test_populate_reports_errors(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Source files that cannot be parsed MUST be reported in the result.'''
    monkeypatch.setitem(_TestDatabase.fetch_files, 'bad.testdb', 'FRITTESTDB\nitem|x|1||||\n')
    plugin.fetch()
    result = plugin.populate()
    assert result.databases == 2
    assert [error.path.name for error in result.errors] == ['bad.testdb']


@pytest.mark.parametrize('manifest', [
    b'not json',
    json.dumps({'version': 1, 'generation': '0' * 32, 'sources': {}}).encode(),
    json.dumps({'version': 0, 'generation': '../x', 'sources': {}}).encode(),
    json.dumps({'version': 0, 'generation': '0' * 32, 'sources': []}).encode(),
    json.dumps({'version': 0, 'generation': '0' * 32, 'sources': {}, 'source_key': 1}).encode(),
    json.dumps({'version': 0, 'generation': '0' * 32, 'sources': {}}).encode(),
])
def test_invalid_manifest(plugin: _TestDatabase, manifest: bytes) -> None:
    '''Invalid manifests, or manifests naming a missing generation, MUST be treated as missing parsed data.'''
    plugin.parsed_path.mkdir(parents=True)
    (plugin.parsed_path / MANIFEST).write_bytes(manifest)
    assert not plugin.populated
    assert plugin.collection is None


def test_unreadable_manifest(plugin: _TestDatabase) -> None:
    '''An unreadable manifest MUST be treated as missing parsed data.'''
    (plugin.parsed_path / MANIFEST).mkdir(parents=True)
    assert not plugin.populated


def test_collection_failure_releases_lock(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If the collection cannot be created, the generation MUST NOT stay locked.'''
    plugin.fetch()
    plugin.populate()

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError('broken')

    monkeypatch.setattr(dbplugin, 'DATCache', fail)
    with pytest.raises(OSError):
        plugin.collection

    manifest = json.loads((plugin.parsed_path / MANIFEST).read_bytes())
    lock = FileLock(plugin.parsed_path / f'{manifest["generation"]}.lock')
    assert lock.acquire(blocking=False)
    lock.release()


def test_collection_reuses_index_connections(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Caches in a parsed collection MUST reuse the connections to their match indexes across matches.'''
    import sqlite3

    from unittest.mock import Mock

    plugin.fetch()
    plugin.populate()
    collection = plugin.collection
    assert collection is not None
    connect = Mock(wraps=sqlite3.connect)
    monkeypatch.setattr(sqlite3, 'connect', connect)

    for _ in range(3):
        for database in collection:
            with cast('Any', database)._open_index():
                pass

    assert connect.call_count == len(tuple(collection))


def test_collection_cache_keeps_generation(plugin: _TestDatabase) -> None:
    '''A cache that outlives its collection MUST keep the generation locked until it is no longer used.'''
    plugin.fetch()
    plugin.populate()
    generation, = _generations(plugin)
    collection = plugin.collection
    assert collection is not None
    database = next(iter(collection))
    with cast('Any', database)._open_index():
        pass

    plugin.plugin_unload()
    del collection
    gc.collect()
    lock = FileLock(generation.with_suffix('.lock'))
    assert not lock.acquire(blocking=False)

    del database
    gc.collect()
    assert lock.acquire(blocking=False)
    lock.release()


def test_collection_follows_other_populate(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The collection MUST follow parsed data written by another instance, while collections returned earlier stay usable.'''
    plugin.fetch()
    plugin.populate()
    old = plugin.collection
    assert old is not None
    assert plugin.collection is old
    old_generation, = _generations(plugin)

    other = _TestDatabase(plugin.config)
    monkeypatch.setattr(_TestDatabase, 'fetch_files', {'c.testdb': _db('New file', 'cccccccc')})
    (plugin.fetch_path / 'a.testdb').unlink()
    (plugin.fetch_path / 'b.testdb').unlink()
    other.fetch()
    assert other.populate().updated
    assert not plugin.needs_update

    new = plugin.collection
    assert new is not None
    assert new is not old
    assert [database.name for database in new] == ['New file']
    assert plugin.collection is new
    # The replaced generation is kept, and still read, while the old collection exists.
    assert sorted(database.name for database in old) == ['A', 'B']
    assert all(len(tuple(database)) == 1 for database in old)
    assert old_generation.is_dir()

    del old
    gc.collect()
    other.populate(force=True)
    assert old_generation not in _generations(plugin)


def _collection(plugin: _TestDatabase) -> DatabaseCollection | None:
    '''Read `plugin.collection` without letting mypy narrow it across reads.'''
    return plugin.collection


def test_collection_cleared_when_parsed_data_removed(plugin: _TestDatabase) -> None:
    '''The collection MUST be None once the parsed data has been removed by another instance.'''
    plugin.fetch()
    plugin.populate()
    assert _collection(plugin) is not None
    (plugin.parsed_path / MANIFEST).unlink()
    assert _collection(plugin) is None
    plugin.populate()
    assert _collection(plugin) is not None
    other = _TestDatabase(plugin.config)
    other.clean(parsed=True)
    assert _collection(plugin) is None


def test_shared_release() -> None:
    '''The release function MUST be called once, after every share has been released once.'''
    calls: list[None] = []
    shared = dbplugin._SharedRelease(lambda: calls.append(None))
    first, second = shared.share(), shared.share()
    first()
    first()
    assert calls == []
    second()
    assert calls == [None]
    second()
    assert calls == [None]
    with pytest.raises(RuntimeError):
        shared.share()


def test_shared_release_threads() -> None:
    '''Shares released from several threads at once MUST call the release function exactly once.'''
    calls: list[None] = []
    shared = dbplugin._SharedRelease(lambda: calls.append(None))
    releases = [shared.share() for _ in range(64)]
    barrier = threading.Barrier(8)

    def run(chunk: list[Any]) -> None:
        barrier.wait()
        for release in chunk:
            release()
            release()

    threads = [threading.Thread(target=run, args=(releases[n::8],)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert calls == [None]


def test_concurrent_populate(plugin: _TestDatabase) -> None:
    '''Concurrent populates MUST be serialized, so that only one writes the parsed data.'''
    plugin.fetch()
    barrier = threading.Barrier(4)
    results: list[bool] = []
    lock = threading.Lock()

    def run() -> None:
        barrier.wait()
        updated = plugin.populate().updated
        with lock:
            results.append(updated)

    threads = [threading.Thread(target=run) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(results) == [False, False, False, True]
    assert len([p for p in plugin.parsed_path.iterdir() if p.is_dir()]) == 1


def test_remote_collection(plugin: _TestDatabase) -> None:
    '''Databases without remote access MUST return None, and remote databases MUST implement it.'''
    assert plugin.remote_collection is None

    remote = cast('type[_TestDatabase]', type(
        'Remote', (_TestDatabase,), {'__slots__': ()}, name='Remote', db_id='remote', description='d', dat_format='frit-test-db',
        homepage='h', remote=True,
    ))
    assert remote.DB_INFO.remote

    with pytest.raises(NotImplementedError):
        remote(DatabasePluginConfig()).remote_collection


@dataclass(frozen=True, kw_only=True, slots=True)
class _OtherConfig(DatabasePluginConfig):
    extra: int = field(default=0, doc='extra')


class _Failing(
    _TestDatabase, name='Failing', db_id='failing', description='d', dat_format='frit-test-db', homepage='h',
):
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        raise PluginException('unavailable')


class _NotDatabase(FritPlugin, name='Not a database'):
    __slots__ = ()

    @property
    def plugin_provides_databases(self: Self) -> bool:
        return True

    def plugin_load(self: Self) -> None:
        pass


class _Duplicate(
    _TestDatabase, name='Duplicate', config=_OtherConfig, db_id='test-db', description='d', dat_format='frit-test-db', homepage='h',
):
    __slots__ = ()


def test_database_plugins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Loaded database plugins MUST be returned by database ID, and duplicates ignored with a warning.'''
    module = ModuleType(_MODNAME)
    vars(module).update(
        FRIT_PLUGIN_API_MIN_VERSION=PLUGIN_API_VERSION,
        FRIT_PLUGIN_MODULE_NAME='Test databases',
        FRIT_PLUGIN_VERSION='1',
        FRIT_PLUGINS=frozendict({'a': _TestDatabase, 'b': _Duplicate, 'c': _Failing, 'd': _NotDatabase}),
    )
    monkeypatch.setitem(sys.modules, _MODNAME, module)
    manager = PluginManager()
    manager.load_plugin_module(_MODNAME, {'b': {'extra': 1}})

    with pytest.warns(PluginWarning, match='already provided database test-db'):
        plugins = database_plugins(manager)

    assert list(plugins) == ['test-db']
    assert type(plugins['test-db']) is _TestDatabase

    with pytest.warns(PluginWarning):
        assert database_plugin('test-db', manager) is plugins['test-db']

    with pytest.warns(PluginWarning), pytest.raises(DatabaseError, match='available databases: test-db'):
        database_plugin('missing', manager)

    manager.load_plugins(PluginKind.ROM)
    manager.shutdown()


def test_manifest_write_failure(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failure to replace the manifest MUST remove the temporary file and the new generation.'''
    plugin.fetch()

    def fail(src: object, dst: object) -> None:
        raise OSError('cannot replace')

    monkeypatch.setattr(dbplugin, 'replace_file', fail)
    with pytest.raises(OSError, match='cannot replace'):
        plugin.populate()

    assert [p.name for p in plugin.parsed_path.iterdir() if not p.name.endswith('.lock')] == []


def test_cleanup_failure_keeps_published_generation(
    plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    '''A failure to delete old generations after the manifest is replaced MUST NOT remove or unpublish the new generation.'''
    plugin.fetch()
    plugin.populate()
    old_generation, = _generations(plugin)
    unlink = Path.unlink

    def fail(self: Path, missing_ok: bool = False) -> None:
        if self.suffix == '.lock' and self.parent == plugin.parsed_path:
            raise OSError('cannot unlink')
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, 'unlink', fail)
    result = plugin.populate(force=True)
    monkeypatch.setattr(Path, 'unlink', unlink)
    assert result.updated
    assert 'cannot unlink' in caplog.text

    manifest = json.loads((plugin.parsed_path / MANIFEST).read_bytes())
    assert (plugin.parsed_path / manifest['generation']).is_dir()
    assert manifest['generation'] != old_generation.name
    reader = _TestDatabase(plugin.config)
    collection = reader.collection
    assert collection is not None
    assert sorted(database.name for database in collection) == ['A', 'B']

    # The leftover lock file of the deleted generation is removed by the next populate.
    assert (plugin.parsed_path / f'{old_generation.name}.lock').exists()
    del collection
    gc.collect()
    plugin.populate(force=True)
    assert not (plugin.parsed_path / f'{old_generation.name}.lock').exists()


def test_cleanup_failure_continues(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A generation that cannot be deleted MUST NOT keep the other old generations from being deleted.'''
    plugin.fetch()
    plugin.populate()
    monkeypatch.setattr(dbplugin.shutil, 'rmtree', lambda path, ignore_errors=False: None)
    plugin.populate(force=True)
    monkeypatch.undo()
    first, second = sorted(_generations(plugin))
    rmtree = dbplugin.shutil.rmtree

    def fail(path: Path, ignore_errors: bool = False) -> None:
        if Path(path) == first:
            raise OSError('cannot delete')
        rmtree(path, ignore_errors=ignore_errors)

    monkeypatch.setattr(dbplugin.shutil, 'rmtree', fail)
    plugin.populate(force=True)
    remaining = _generations(plugin)
    assert first in remaining
    assert second not in remaining
    assert len(remaining) == 2


def test_clean_removes_orphaned_lock_files(plugin: _TestDatabase) -> None:
    '''clean() MUST remove generation lock files whose generations no longer exist.'''
    plugin.fetch()
    plugin.populate()
    orphan = plugin.parsed_path / f'{"0" * 32}.lock'
    orphan.touch()
    plugin.clean(parsed=True)
    assert not orphan.exists()
    assert _generations(plugin) == []


def test_clean_raises_cleanup_failure(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''clean() MUST report a generation that cannot be deleted.'''
    plugin.fetch()
    plugin.populate()

    def fail(path: Path, ignore_errors: bool = False) -> None:
        raise OSError('cannot delete')

    monkeypatch.setattr(dbplugin.shutil, 'rmtree', fail)
    with pytest.raises(OSError, match='cannot delete'):
        plugin.clean(parsed=True)


def test_cleanup_keeps_undeletable_generation(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A generation that cannot be deleted MUST keep its lock file.'''
    plugin.fetch()
    plugin.populate()
    monkeypatch.setattr(dbplugin.shutil, 'rmtree', lambda path, ignore_errors=False: None)
    plugin.populate(force=True)
    generations = [p for p in plugin.parsed_path.iterdir() if p.is_dir()]
    assert len(generations) == 2
    assert all((plugin.parsed_path / f'{p.name}.lock').exists() for p in generations)


def test_status(plugin: _TestDatabase, tmp_path: Path) -> None:
    '''The status MUST describe the database and its local copy, and report errors instead of the state.'''
    info = {'description': 'A test database', 'format': 'frit-test-db', 'homepage': 'https://example.invalid/', 'remote': False,
            'exportable': True, 'fetchable': True}
    assert plugin.status() == {**info, 'fetched': False, 'populated': False, 'incomplete': False, 'needs_update': False}

    plugin.fetch()
    assert plugin.status(paths=True) == {
        **info, 'fetched': True, 'populated': False, 'incomplete': False, 'needs_update': True,
        'fetch_path': str(plugin.fetch_path), 'parsed_path': str(plugin.parsed_path), 'sources': [str(plugin.fetch_path)],
        'parse_errors': [],
    }

    unconfigured = _TestDatabase(DatabasePluginConfig())
    assert unconfigured.status(paths=True) == {**info, 'error': 'No state directory is configured for the test-db database.'}


def _unexportable() -> type[_TestDatabase]:
    return cast('type[_TestDatabase]', type(
        'Unexportable', (_TestDatabase,), {'__slots__': ()}, name='Unexportable', db_id='unexportable', description='d',
        dat_format='frit-test-db', homepage='h', exportable=False,
    ))


def test_export(plugin: _TestDatabase, tmp_path: Path) -> None:
    '''Exporting MUST copy the source files with their layout, leaving out hidden files, into a new directory.'''
    plugin.fetch()
    (plugin.fetch_path / 'sub').mkdir()
    (plugin.fetch_path / 'sub' / 'c.testdb').write_text('c')
    (plugin.fetch_path / '.partial.tmp').write_text('x')

    target = tmp_path / 'out' / 'export'
    assert plugin.export(target) == 3
    assert sorted(str(p.relative_to(target)) for p in target.rglob('*') if p.is_file()) == ['a.testdb', 'b.testdb', os.path.join('sub', 'c.testdb')]
    assert (target / 'a.testdb').read_text() == _db('A', 'aaaaaaaa')
    assert not (plugin.fetch_path / 'a.testdb').samefile(target / 'a.testdb')
    assert [p.name for p in target.parent.iterdir()] == ['export']

    with pytest.raises(FileExistsError):
        plugin.export(target)


def test_export_refused(plugin: _TestDatabase, tmp_path: Path) -> None:
    '''Exporting MUST fail for databases that are not exportable or have no files, without creating the target.'''
    with pytest.raises(DatabaseError, match='have been fetched or found'):
        plugin.export(tmp_path / 'out')

    unexportable = _unexportable()
    assert not unexportable.DB_INFO.exportable
    instance = unexportable(DatabasePluginConfig(state_dir=tmp_path / 'state'))
    instance.fetch()

    with pytest.raises(DatabaseError, match='does not support exporting'):
        instance.export(tmp_path / 'out')

    assert instance.status()['exportable'] is False
    assert not (tmp_path / 'out').exists()


def test_export_failure_cleans_up(plugin: _TestDatabase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failed export MUST remove its staging directory, and MUST NOT replace a target that appeared while copying.'''
    plugin.fetch()
    target = tmp_path / 'out'
    real = dbplugin.copy_sources

    def racing(sources: tuple[Path, ...], staging: Path, /, **kwargs: bool) -> int:
        count = real(sources, staging, **kwargs)
        target.mkdir()
        return count

    monkeypatch.setattr(dbplugin, 'copy_sources', racing)

    with pytest.raises(FileExistsError):
        plugin.export(target)

    assert list(tmp_path.glob('.out.*')) == []
    assert list(target.iterdir()) == []


def test_copy_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Sources MUST be copied or linked under their relative paths, and clashing paths MUST be rejected.'''
    first = tmp_path / 'first'
    first.mkdir()
    (first / 'a.dat').write_text('a')
    single = tmp_path / 'b.dat'
    single.write_text('b')

    assert copy_sources((first, single), tmp_path / 'linked', link=True) == 2
    assert (tmp_path / 'linked' / 'a.dat').read_text() == 'a'
    assert (tmp_path / 'linked' / 'b.dat').read_text() == 'b'

    def no_link(source: Path, destination: Path) -> None:
        raise OSError('links are not supported')

    monkeypatch.setattr(dbplugin.os, 'link', no_link)
    assert copy_sources((first,), tmp_path / 'copied', link=True) == 1
    assert not (tmp_path / 'copied' / 'a.dat').samefile(first / 'a.dat')

    clash = tmp_path / 'clash'
    clash.mkdir()
    (clash / 'b.dat').write_text('other')

    with pytest.raises(DatabaseError, match='would be exported as b.dat'):
        copy_sources((single, clash), tmp_path / 'clashing')


def test_copy_sources_linked(tmp_path: Path) -> None:
    '''Sources MUST be hard linked if this is requested and supported.'''
    require_hard_links(tmp_path)
    source = tmp_path / 'a.dat'
    source.write_text('a')
    assert copy_sources((source,), tmp_path / 'linked', link=True) == 1
    assert (tmp_path / 'linked' / 'a.dat').samefile(source)


def test_export_sources_blocks_fetch(plugin: _TestDatabase) -> None:
    '''The sources of an export MUST NOT be fetched again until the export finishes.'''
    plugin.fetch()
    fetched = threading.Event()

    def fetch() -> None:
        plugin.fetch()
        fetched.set()

    thread = threading.Thread(target=fetch)

    with plugin.export_sources() as sources:
        assert sources == (plugin.fetch_path,)
        thread.start()
        assert not fetched.wait(0.2)

    thread.join()
    assert fetched.is_set()


class _StagedDatabase(
    DatabasePlugin, name='Staged database', db_id='staged-db', description='A staged test database', dat_format='frit-test-db',
    homepage='https://example.invalid/', staged_fetch=True,
):
    '''Writes `fetch_files` of the class and removes other files when fetched, failing after the first file if `fail` is set.'''
    __slots__ = ()

    fetch_files: dict[str, str] = {}
    fail: bool = False

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        for name, data in self.fetch_files.items():
            if (target / name).is_file() and (target / name).read_text() == data:
                continue

            dbplugin._write_atomic(target / name, data.encode())

            if self.fail:
                raise DatabaseError('Download failed')

        for path in target.iterdir():
            if path.name not in self.fetch_files and not path.name.startswith('.'):
                path.unlink()


def test_staged_fetch_metadata() -> None:
    '''staged_fetch MUST be recorded in META, default to False, not be inherited, and be rejected for unfetchable databases.'''
    assert type(_TestDatabase.META) is dbplugin._DatabasePluginMeta
    assert not _TestDatabase.META.staged_fetch
    assert _StagedDatabase.META.staged_fetch
    assert _StagedDatabase.META.config is DatabasePluginConfig

    sub = cast('type[_StagedDatabase]', type('Sub', (_StagedDatabase,), {'__slots__': ()}, name='Sub'))
    assert not sub.META.staged_fetch

    with pytest.raises(PluginException, match='must not give staged_fetch'):
        type(
            'Bad', (DatabasePlugin,), {'__slots__': (), '_discover': lambda self: ()}, name='Bad', db_id='bad', description='d',
            dat_format='frit-test-db', homepage='h', fetchable=False, staged_fetch=True,
        )


@pytest.fixture
def staged(tmp_path: Path, test_format: type[FileDatabase], monkeypatch: pytest.MonkeyPatch) -> _StagedDatabase:
    monkeypatch.setattr(_StagedDatabase, 'fetch_files', {'a.testdb': _db('A', 'aaaaaaaa'), 'b.testdb': _db('B', 'bbbbbbbb')})
    monkeypatch.setattr(_StagedDatabase, 'fail', False)
    return _StagedDatabase(DatabasePluginConfig(state_dir=tmp_path / 'state'))


def _contents(path: Path) -> dict[str, str]:
    return {child.name: child.read_text() for child in path.iterdir()}


def _published(plugin: _StagedDatabase) -> Path:
    path = plugin._published_fetch_path()
    assert path is not None
    return path


def _fetch_generations(plugin: _StagedDatabase) -> list[str]:
    return sorted(p.name for p in plugin.fetch_path.iterdir() if p.name != dbplugin.MANIFEST)


def test_staged_fetch(staged: _StagedDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A staged fetch MUST only publish the fetched files if it succeeds, and MUST remove the previous generation.'''
    staged.fetch()
    first = _published(staged)
    assert first.parent == staged.fetch_path == staged.state_path / 'fetched'
    assert json.loads((staged.fetch_path / dbplugin.MANIFEST).read_text()) == {'version': 1, 'generation': first.name}
    before = _contents(first)
    (first / '.hidden').write_text('kept')
    assert sorted(p.name for p in staged.state_path.iterdir()) == ['fetch.lock', 'fetched']
    assert _fetch_generations(staged) == [first.name]

    monkeypatch.setattr(_StagedDatabase, 'fetch_files', {'a.testdb': _db('A2', 'cccccccc'), 'c.testdb': _db('C', 'dddddddd')})
    monkeypatch.setattr(_StagedDatabase, 'fail', True)

    with pytest.raises(DatabaseError, match='Download failed'):
        staged.fetch()

    assert _published(staged) == first
    assert _contents(first) == before | {'.hidden': 'kept'}
    assert _fetch_generations(staged) == [first.name]

    monkeypatch.setattr(_StagedDatabase, 'fail', False)
    monkeypatch.setattr(_StagedDatabase, 'fetch_files', {'a.testdb': _db('A2', 'cccccccc'), 'b.testdb': _db('B', 'bbbbbbbb')})
    staged.fetch()
    second = _published(staged)
    assert second != first
    assert _contents(second) == {'a.testdb': _db('A2', 'cccccccc'), 'b.testdb': _db('B', 'bbbbbbbb'), '.hidden': 'kept'}
    assert _fetch_generations(staged) == [second.name]
    assert staged.sources() == (second,)
    assert staged.status(paths=True)['fetch_path'] == str(second)


def test_staged_fetch_open_files(staged: _StagedDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A staged fetch MUST succeed while files of the published generation are open, which then stay readable.'''
    staged.fetch()
    first = _published(staged)
    monkeypatch.setattr(_StagedDatabase, 'fetch_files', {'a.testdb': _db('A2', 'cccccccc')})

    with open_shared(first / 'a.testdb') as file:
        staged.fetch()
        assert file.read() == _db('A', 'aaaaaaaa').encode()

    assert _contents(_published(staged)) == {'a.testdb': _db('A2', 'cccccccc')}
    staged.fetch()
    assert _fetch_generations(staged) == [_published(staged).name]


def test_staged_fetch_publish_failure(staged: _StagedDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failure to publish the fetched files MUST leave the previous files in use and remove the new generation.'''
    staged.fetch()
    first = _published(staged)
    before = _contents(first)
    monkeypatch.setattr(_StagedDatabase, 'fetch_files', {'a.testdb': _db('A2', 'cccccccc')})

    def fail(source: Path, target: Path) -> None:
        raise OSError('replace failed')

    replace_file = plugin_module.replace_file
    monkeypatch.setattr(plugin_module, 'replace_file', fail)

    with pytest.raises(OSError, match='replace failed'):
        staged.fetch()

    monkeypatch.setattr(plugin_module, 'replace_file', replace_file)
    assert _published(staged) == first
    assert _contents(first) == before
    assert _fetch_generations(staged) == [first.name]
    assert staged.populate().databases == 2


def test_staged_fetch_leftovers(staged: _StagedDatabase) -> None:
    '''Unpublished generations MUST be ignored by readers and removed by the next fetch, populate, or clean.'''
    staged.fetch()
    first = _published(staged)
    leftover = staged.fetch_path / ('0' * 32)
    leftover.mkdir()
    (leftover / 'x.testdb').write_text(_db('X', 'eeeeeeee'))
    other = staged.fetch_path / 'notes'
    other.mkdir()
    assert staged.sources() == (first,)

    staged.populate()
    assert _fetch_generations(staged) == sorted((first.name, 'notes'))

    leftover.mkdir()
    staged.clean()
    assert sorted(p.name for p in staged.state_path.iterdir()) == ['fetch.lock', 'parsed', 'populate.lock']
    assert staged.sources() == ()


@pytest.mark.parametrize('manifest', (b'not json', b'[]', b'{"version": 1}', b'{"version": 0, "generation": "%s"}' % (b'0' * 32),
                                      b'{"version": true, "generation": "%s"}' % (b'0' * 32)))
def test_staged_fetch_invalid_manifest(staged: _StagedDatabase, manifest: bytes, caplog: pytest.LogCaptureFixture) -> None:
    '''Invalid fetch manifests MUST be ignored and replaced by the next fetch.'''
    staged.fetch_path.mkdir(parents=True)
    (staged.fetch_path / dbplugin.MANIFEST).write_bytes(manifest)
    (staged.fetch_path / ('0' * 32)).mkdir()
    assert staged.sources() == ()
    assert 'fetch manifest of the staged-db database' in caplog.text

    staged.fetch()
    assert _contents(_published(staged)) == {'a.testdb': _db('A', 'aaaaaaaa'), 'b.testdb': _db('B', 'bbbbbbbb')}
    assert _fetch_generations(staged) == [_published(staged).name]


def test_staged_fetch_later_layout(staged: _StagedDatabase) -> None:
    '''Files fetched with a later layout version MUST NOT be read or replaced.'''
    staged.fetch_path.mkdir(parents=True)
    manifest = json.dumps({'version': 2, 'generation': '0' * 32})
    (staged.fetch_path / dbplugin.MANIFEST).write_text(manifest)

    for action in (staged.sources, staged.fetch, staged.populate):
        with pytest.raises(DatabaseError, match='layout version 2'):
            action()

    assert (staged.fetch_path / dbplugin.MANIFEST).read_text() == manifest


def test_staged_fetch_shares_unchanged(staged: _StagedDatabase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A staged fetch MUST share unchanged files with the previous ones.'''
    require_hard_links(tmp_path)
    staged.fetch()
    unchanged = (_published(staged) / 'b.testdb').stat().st_ino
    monkeypatch.setattr(_StagedDatabase, 'fetch_files', {'a.testdb': _db('A2', 'cccccccc'), 'b.testdb': _db('B', 'bbbbbbbb')})
    staged.fetch()
    assert (_published(staged) / 'b.testdb').stat().st_ino == unchanged


def _legacy(staged: _StagedDatabase, name: str = 'dats') -> Path:
    '''Write files as a fetch with layout version 0 left them, in the directory `name` of the state directory.'''
    legacy = staged.state_path / name
    legacy.mkdir(parents=True)
    (legacy / 'a.testdb').write_text(_db('A', 'aaaaaaaa'))
    (legacy / 'b.testdb').write_text(_db('B', 'bbbbbbbb'))
    (legacy / '.hidden').write_text('kept')
    return legacy


@pytest.mark.parametrize('name', ('dats', 'dats.old'))
@pytest.mark.parametrize('action', ('fetch', 'populate', 'export', 'clean'))
def test_staged_fetch_converts_legacy_layout(
    staged: _StagedDatabase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, action: str,
) -> None:
    '''Files fetched with layout version 0 MUST be read until they are converted to the current layout, which MUST happen
       whenever the fetch lock is held exclusively.'''
    legacy = _legacy(staged, name)
    (staged.state_path / 'dats.new').mkdir()
    assert staged.sources() == (legacy,)
    monkeypatch.setattr(_StagedDatabase, 'fetch_files', {'a.testdb': _db('A', 'aaaaaaaa'), 'c.testdb': _db('C', 'cccccccc')})

    match action:
        case 'fetch':
            staged.fetch()
        case 'populate':
            assert staged.populate().databases == 2
        case 'export':
            assert staged.export(tmp_path / 'export') == 2
        case _:
            staged.clean()
            assert sorted(p.name for p in staged.state_path.iterdir()) == ['fetch.lock']
            return

    published = _published(staged)
    assert published.parent == staged.fetch_path
    assert not any((staged.state_path / legacy_name).exists() for legacy_name in ('dats', 'dats.old', 'dats.new'))
    assert _contents(published) == {'a.testdb': _db('A', 'aaaaaaaa'), '.hidden': 'kept'} | (
        {'c.testdb': _db('C', 'cccccccc')} if action == 'fetch' else {'b.testdb': _db('B', 'bbbbbbbb')})


@pytest.mark.parametrize('name', ('dats', 'dats.old'))
@pytest.mark.parametrize('action', ('fetch', 'populate', 'export'))
def test_staged_fetch_shares_legacy(
    staged: _StagedDatabase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, action: str,
) -> None:
    '''Unchanged files fetched with layout version 0 MUST be shared, not copied, when they are converted to the current layout.'''
    require_hard_links(tmp_path)
    unchanged = (_legacy(staged, name) / 'a.testdb').stat().st_ino
    monkeypatch.setattr(_StagedDatabase, 'fetch_files', {'a.testdb': _db('A', 'aaaaaaaa')})

    match action:
        case 'fetch':
            staged.fetch()
        case 'populate':
            staged.populate()
        case _:
            staged.export(tmp_path / 'export')

    assert (_published(staged) / 'a.testdb').stat().st_ino == unchanged


def test_staged_fetch_legacy_removal_retried(staged: _StagedDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Directories of layout version 0 that cannot be removed MUST be ignored once converted, and removed later.'''
    legacy = _legacy(staged)
    link = staged.state_path / 'dats.new'
    require_symlinks(staged.state_path)
    link.symlink_to(legacy, target_is_directory=True)
    real = shutil.rmtree
    monkeypatch.setattr(shutil, 'rmtree', lambda *args, **kwargs: None)
    staged.populate()
    assert legacy.is_dir()
    assert not link.is_symlink()
    assert staged.sources() == (_published(staged),)

    monkeypatch.setattr(shutil, 'rmtree', real)
    staged.fetch()
    assert not legacy.exists()


def test_staged_fetch_conversion_failure(staged: _StagedDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failed conversion MUST leave the files of layout version 0 in use, and remove the partial generation.'''
    legacy = _legacy(staged)

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError('copy failed')

    monkeypatch.setattr(shutil, 'copytree', fail)

    with pytest.raises(OSError, match='copy failed'):
        staged.fetch()

    assert staged.sources() == (legacy,)
    assert not staged.fetch_path.exists() or _fetch_generations(staged) == []


def test_unstaged_fetch_keeps_partial_files(plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Plugins that do not give staged_fetch MUST fetch directly into fetch_path.'''
    seen: list[Path] = []
    real = _TestDatabase._fetch

    def fetch(self: _TestDatabase, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        seen.append(target)
        real(self, target, progress, options)

    monkeypatch.setattr(_TestDatabase, '_fetch', fetch)
    plugin.fetch()
    assert seen == [plugin.fetch_path]


def test_dat_plugin_misc_edge_cases(
    tmp_path: Path, plugin: _TestDatabase, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    '''Cover _link_or_copy fallback, _hold_fetch_files, invalid manifest fingerprint, and cleanup OSError.'''
    import logging
    import os

    from frit.core.dat.plugin import _link_or_copy

    # _link_or_copy falls back to shutil.copy2 when os.link raises OSError
    src = tmp_path / 'src.txt'
    dst = tmp_path / 'dst.txt'
    src.write_bytes(b'abc')
    monkeypatch.setattr(os, 'link', lambda _s, _d: (_ for _ in ()).throw(OSError('cross-device')))
    _link_or_copy(str(src), str(dst))
    assert dst.read_bytes() == b'abc'

    # _hold_fetch_files acquires shared fetch lock
    with plugin._hold_fetch_files():
        assert plugin.state_path.is_dir()

    # Invalid dependency fingerprint length in manifest
    plugin.fetch()
    plugin.populate()
    manifest_path = plugin.parsed_path / MANIFEST
    manifest = json.loads(manifest_path.read_bytes())
    manifest['dependencies'] = [['/some/path', ['/some/path', 1, 2]]]
    manifest_path.write_bytes(json.dumps(manifest).encode('utf-8'))
    with caplog.at_level(logging.WARNING):
        assert plugin.collection is None
    assert 'invalid dependency fingerprint' in caplog.text

    # __cleanup raising OSError during populate is logged as a warning
    plugin.populate(force=True)
    monkeypatch.setattr(_TestDatabase, '_DatabasePlugin__cleanup', lambda _self, _gen: (_ for _ in ()).throw(OSError('busy')))
    with caplog.at_level(logging.WARNING):
        plugin.populate(force=True)
    assert 'Could not delete old parsed data' in caplog.text


def test_clean_symlinks(tmp_path: Path) -> None:
    '''clean() MUST refuse a directory of parsed data or a state directory that is a symbolic link.'''
    require_symlinks(tmp_path, follow=False)
    bad_parsed = tmp_path / 'bad_parsed_state'
    bad_parsed.mkdir()
    p1 = _TestDatabase(DatabasePluginConfig(state_dir=bad_parsed))
    p1.state_path.mkdir(parents=True, exist_ok=True)
    real_parsed = tmp_path / 'real_parsed'
    real_parsed.mkdir()
    p1.parsed_path.symlink_to(real_parsed)
    with pytest.raises(DatabaseError, match='symlinked parsed directory'):
        p1.clean(parsed=True)

    bad_state = tmp_path / 'bad_state_root'
    bad_state.mkdir()
    p2 = _TestDatabase(DatabasePluginConfig(state_dir=bad_state))
    p2.state_path.parent.mkdir(parents=True, exist_ok=True)
    p2.state_path.symlink_to(real_parsed)
    with pytest.raises(DatabaseError, match='symlinked database state directory'):
        p2.clean()

