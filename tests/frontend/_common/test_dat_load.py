# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the loading of DATs and managed databases shared by the frontends.'''

from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
lazy import pickle

lazy from concurrent.futures import ThreadPoolExecutor

import pytest

import frit.frontend._common.dat_load as load_module

from frit.config import Config
from frit.config.model import CONFIG_VERSION
lazy from frit.core.dat import diskcache
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.core.dat.plugin import DatabaseParseError
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import path_fingerprint
lazy from frit.frontend._common.dat_filter import build_filter
lazy from frit.frontend._common.dat_source import DatabaseID
lazy from frit.frontend._common.scan import RunCancelled

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path
    from typing import Any

    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.formats.frit_cache import DATCache
    from frit.core.dat.plugin import PopulateProgress


@pytest.fixture
def dats(tmp_path: Path) -> Path:
    '''Create a directory with the DATs `homebrew.dat` and `sub/other.dat`, named `Homebrew` and `Other`.'''
    path = tmp_path / 'dats'
    (path / 'sub').mkdir(parents=True)
    for file, name in ((path / 'homebrew.dat', 'Homebrew'), (path / 'sub' / 'other.dat', 'Other')):
        file.write_text(
            f'<?xml version="1.0"?><datafile><header><name>{name}</name></header>'
            '<game name="Game"><rom name="game.bin" size="1" crc="01234567"/></game></datafile>',
            encoding='utf-8',
        )
    return path


@pytest.mark.parametrize('cached', (True, False))
def test_load_collection(cached: bool, dats: Path, tmp_path: Path) -> None:
    '''The DATs MUST be loaded in order, through the disk cache when one is given.'''
    sources = load_module.DatSources(
        databases=((dats / 'sub' / 'other.dat', 'logiqx-xml'), (dats / 'homebrew.dat', 'logiqx-xml')),
        skip_container_formats=(),
        mem_entries=None if cached else 1,
        disk_cache=(tmp_path / 'cache', 4) if cached else None,
    )
    collection = load_module.load_collection(sources)

    assert [database.name for database in collection] == ['Other', 'Homebrew']
    assert (tmp_path / 'cache').is_dir() is cached


def test_load_collection_mixed_cache(dats: Path, tmp_path: Path) -> None:
    '''Managed paths must bypass the worker cache while neighboring DATs use it.'''
    path, managed = dats / 'homebrew.dat', dats / 'sub' / 'other.dat'
    cache = tmp_path / 'cache'
    sources = load_module.DatSources(
        databases=((path, 'logiqx-xml'), (managed, 'logiqx-xml')),
        skip_container_formats=(), mem_entries=None, disk_cache=(cache, 4), direct_paths=frozenset((managed,)),
    )
    assert [database.name for database in load_module.load_collection(sources)] == ['Homebrew', 'Other']
    assert DiskCache(cache, max_entries=4).stat().entries == 1


def test_load_dat_sources(dats: Path) -> None:
    '''Collections from multiple sources retain the original database order.'''
    sources = (dats / 'sub' / 'other.dat', dats / 'homebrew.dat')
    collection = load_module.load_dat_sources(
        sources,
        lambda path: load_module.DatabaseCollection.scan(path, formats=('logiqx-xml',)),
    )
    assert [database.name for database in collection] == ['Other', 'Homebrew']


def test_load_collection_marks_once(dats: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''All cached DATs MUST be loaded at once, so that they are marked together, and only the others one by one.'''
    paths = (dats / 'homebrew.dat', dats / 'sub' / 'other.dat')
    cache = DiskCache(tmp_path / 'cache')
    cache.store(LogiqxDAT(paths[1]))
    calls: list[int] = []
    load_cached = DiskCache.load_cached

    def recording(self: DiskCache, targets: Sequence[Any], **options: Any) -> dict[int, DATCache]:
        calls.append(len(targets))
        return load_cached(self, targets, **options)

    monkeypatch.setattr(DiskCache, 'load_cached', recording)
    sources = load_module.DatSources(
        databases=tuple((path, 'logiqx-xml') for path in paths), skip_container_formats=(), mem_entries=None, disk_cache=(tmp_path / 'cache', 4),
    )
    assert [database.name for database in load_module.load_collection(sources)] == ['Homebrew', 'Other']
    assert calls == [2, 1]
    calls.clear()
    assert [database.name for database in load_module.load_collection(sources)] == ['Homebrew', 'Other']
    assert calls == [2]


def test_load_collection_cache_failure(
    dats: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    '''Failures to mark the DATs as used MUST be logged without failing.'''
    def fail(*args: object) -> None:
        raise OSError('read-only')

    DiskCache(tmp_path / 'cache').store(LogiqxDAT(dats / 'homebrew.dat'))
    monkeypatch.setattr(diskcache._Index, 'mark', fail)
    sources = load_module.DatSources(
        databases=((dats / 'homebrew.dat', 'logiqx-xml'),), skip_container_formats=(), mem_entries=None, disk_cache=(tmp_path / 'cache', 4),
    )

    assert len(load_module.load_collection(sources)) == 1
    assert f'Could not update the DAT cache in {tmp_path / "cache"}: read-only' in caplog.text


def test_worker_collection(dats: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The collection of a process MUST be loaded once for the same DATs, and only the last one MUST be kept.'''
    loaded: list[load_module.DatSources] = []
    load = load_module.load_collection

    def counting(sources: load_module.DatSources) -> DatabaseCollection:
        loaded.append(sources)
        return load(sources)

    monkeypatch.setattr(load_module, 'load_collection', counting)
    monkeypatch.setattr(load_module, '_WORKER_COLLECTION', {})
    first = load_module.DatSources(databases=((dats / 'homebrew.dat', 'logiqx-xml'),), skip_container_formats=(), mem_entries=None, disk_cache=None)
    second = load_module.DatSources(databases=(), skip_container_formats=(), mem_entries=None, disk_cache=None)

    collection = load_module.worker_collection(first)
    assert load_module.worker_collection(first) is collection
    assert len(load_module.worker_collection(second)) == 0
    assert load_module.worker_collection(first) is not collection
    assert loaded == [first, second, first]
    assert tuple(load_module._WORKER_COLLECTION) == (first,)


def test_worker_collection_state(dats: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The collection MUST be loaded again when the files it is read from have another state.'''
    monkeypatch.setattr(load_module, '_WORKER_COLLECTION', {})
    path = dats / 'homebrew.dat'
    sources = load_module.DatSources(databases=((path, 'logiqx-xml'),), skip_container_formats=(), mem_entries=None, disk_cache=None)
    state = ((path, path_fingerprint(path)),)

    collection = load_module.worker_collection(sources, state)
    assert load_module.worker_collection(sources, state) is collection
    other = load_module.worker_collection(sources, ((path, None),))
    assert other is not collection
    assert load_module.worker_collection(sources, ((path, None),)) is other


def test_worker_collection_threads(dats: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Threads that need the same DATs at once MUST share one collection, also when the sources were sent between processes.'''
    monkeypatch.setattr(load_module, '_WORKER_COLLECTION', {})
    sources = load_module.DatSources(
        databases=((dats / 'homebrew.dat', 'logiqx-xml'),), skip_container_formats=(), mem_entries=None, disk_cache=None,
    )

    with ThreadPoolExecutor(4) as executor:
        copies = [pickle.loads(pickle.dumps(sources)) for _ in range(8)]  # nosec B301
        collections = tuple(executor.map(load_module.worker_collection, copies))

    assert all(collection is collections[0] for collection in collections)


def test_worker_collection_failure(dats: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A DAT that cannot be loaded MUST raise its error each time, and MUST NOT replace the collection loaded before.'''
    monkeypatch.setattr(load_module, '_WORKER_COLLECTION', {})
    good = load_module.DatSources(
        databases=((dats / 'homebrew.dat', 'logiqx-xml'),), skip_container_formats=(), mem_entries=None, disk_cache=None,
    )
    collection = load_module.worker_collection(good)
    (dats / 'bad.dat').write_text('<?xml version="1.0"?><datafile>', encoding='utf-8')
    bad = load_module.DatSources(
        databases=(*good.databases, (dats / 'bad.dat', 'logiqx-xml')), skip_container_formats=(), mem_entries=None, disk_cache=None,
    )

    for _ in range(2):
        with pytest.raises((FRITException, ValueError)):
            load_module.worker_collection(bad)

    assert load_module.worker_collection(good) is collection


def _plugin(**attributes: object) -> Any:
    '''Return a stand-in for the plugin of a fetched and parsed database, with some of its attributes replaced.'''
    return SimpleNamespace(**{
        'DB_INFO': SimpleNamespace(db_id='test', fetchable=True), 'fetched': True, 'populated': True, 'needs_update': False,
        'collection': 'collection', 'incomplete': False, 'parse_errors': (), **attributes,
    })


def _unexpected(value: object, /) -> None:
    pytest.fail(f'Unexpected warning: {value}')


@pytest.mark.parametrize(('fetchable', 'problem'), ((True, 'NOT_FETCHED'), (False, 'NOT_FOUND')))
def test_database_not_fetched(fetchable: bool, problem: str) -> None:
    '''A database without fetched or parsed files MUST NOT be parsed, and be reported according to whether it can be fetched.'''
    plugin = _plugin(DB_INFO=SimpleNamespace(db_id='test', fetchable=fetchable), fetched=False, populated=False, needs_update=True)

    with pytest.raises(load_module.DatabaseUnavailable, match='test database is not available') as info:
        load_module.database_collection(plugin, outdated=_unexpected, incomplete=_unexpected)

    assert info.value.problem is load_module.DatabaseProblem[problem]
    assert info.value.failure is None


def test_database_parsed_first() -> None:
    '''The files of a database MUST be parsed first if they changed, within the context given for the progress.'''
    events: list[object] = []

    @contextmanager
    def progress() -> Iterator[PopulateProgress | None]:
        events.append('start')
        yield lambda completed, total: events.append((completed, total))
        events.append('end')

    def populate(callback: PopulateProgress) -> None:
        callback(1, 2)

    plugin = _plugin(needs_update=True, populate=populate)
    assert cast('object', load_module.database_collection(
        plugin, outdated=_unexpected, incomplete=_unexpected, progress=progress,
    )) == 'collection'
    assert events == ['start', (1, 2), 'end']

    plugin.needs_update = False
    load_module.database_collection(plugin, outdated=_unexpected, incomplete=_unexpected, progress=progress)
    assert len(events) == 3


def test_database_parse_failures() -> None:
    '''Parsing failures MUST be warnings while there is parsed data to use, and an error otherwise.'''
    failure = DatabaseParseError('unreadable', ())

    def populate(callback: PopulateProgress | None) -> None:
        assert callback is None
        raise failure

    outdated: list[DatabaseParseError] = []
    incomplete: list[int] = []
    plugin = _plugin(needs_update=True, populate=populate, incomplete=True, parse_errors=('a', 'b'))
    load_module.database_collection(plugin, outdated=outdated.append, incomplete=incomplete.append)
    assert outdated == [failure]
    assert incomplete == [2]

    plugin.collection = None

    with pytest.raises(load_module.DatabaseUnavailable) as info:
        load_module.database_collection(plugin, outdated=_unexpected, incomplete=_unexpected)

    assert info.value.problem is load_module.DatabaseProblem.NOT_PARSED
    assert info.value.failure is failure


def _load(*sources: Path | DatabaseID, config: Config, **options: Any) -> load_module.LoadedDats:
    '''Load DATs without a frontend, with a managed database for the ID `test` that holds nothing.'''
    def load_database(db_id: str) -> DatabaseCollection:
        return load_module.DatabaseCollection()

    return load_module.load_dats(sources, config=config, loading=nullcontext, load_database=load_database, check_cancelled=lambda: None, **options)


@pytest.fixture
def config(tmp_path: Path) -> Config:
    config = Config(version=CONFIG_VERSION)
    return config.model_copy(update={'cache': config.cache.model_copy(update={'path': tmp_path / 'cache'})})


@pytest.mark.parametrize('cached', (False, True))
def test_load_dats(cached: bool, dats: Path, config: Config) -> None:
    '''The DATs MUST be described in the order of the sources, with the paths of their own files also if they come from the disk cache.'''
    if cached:
        _load(dats, config=config)
    loaded = _load(dats / 'sub' / 'other.dat', dats, config=config, named=True)

    assert [database.name for database in loaded.collection] == ['Other', 'Homebrew', 'Other']
    assert loaded.paths == (dats / 'sub' / 'other.dat', dats / 'homebrew.dat', dats / 'sub' / 'other.dat')
    assert loaded.folders == ('', '', 'sub')
    assert loaded.file_names == ('other', 'homebrew', 'other')
    assert _load(dats, config=config).file_names == ()


@pytest.mark.parametrize('named', (False, True))
def test_select_dats(named: bool, dats: Path, config: Config) -> None:
    '''A selection of the DATs MUST be described for the workers in the same order, and keep the filter.'''
    entry_filter = build_filter(filter_regex_exclude=['Game'])
    loaded = _load(dats, config=config, named=named, entry_filter=entry_filter)
    chosen = loaded.select((1,))

    assert [database.name for database in chosen.collection] == ['Other']
    assert [database.name for database in load_module.load_collection(chosen.sources)] == ['Other']
    assert (chosen.paths, chosen.folders) == ((dats / 'sub' / 'other.dat',), ('sub',))
    assert chosen.file_names == (('other',) if named else ())
    assert [passed for *_, passed in chosen.collection.entries()] == [False]
    assert [database.name for database in loaded.select((1, 0)).collection] == ['Other', 'Homebrew']


def test_load_dats_errors(dats: Path, config: Config) -> None:
    '''Each DAT that cannot be loaded MUST be an error that names it, and a cancelled run MUST NOT load any.'''
    (dats / 'homebrew.dat').write_text('<?xml version="1.0"?><datafile><game name="cut">', encoding='utf-8')

    with pytest.raises(load_module.DatLoadError, match=r'homebrew\.dat'):
        _load(dats, config=config)
    with pytest.raises(load_module.DatLoadError, match='No DATs found in the test database'):
        _load(DatabaseID(id='test'), config=config)
    with pytest.raises(load_module.DatLoadError, match='missing'):
        _load(dats / 'missing.dat', config=config)

    def stop() -> None:
        raise RunCancelled

    with pytest.raises(RunCancelled):
        load_module.load_dats((dats,), config=config, loading=pytest.fail, load_database=pytest.fail, check_cancelled=stop)
