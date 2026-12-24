# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.cache.'''

import logging
import os
import sqlite3
import subprocess
import sys

from contextlib import closing
from dataclasses import replace
from hashlib import blake2b
from threading import Barrier, Event, Thread
from typing import TYPE_CHECKING

import pytest

from frit.core import sqlite
from frit.core.filelock import FileLock
from frit.core.plugin import ROMInfoCacheAction
from frit.core.rom import cache as cache_module
from frit.core.rom.cache import HashValue, LookupRequest, LookupResult, RecordEnvironment, ROMDiskCache, ROMResult, Selection
from frit.core.util import path_fingerprint

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path
    from typing import Any, Self

    from frit.core.rom.cache import EnvironmentCheck, RecordKind, ROMInfoCompression
    from frit.core.types.info import SafeInfoProp

KEEP = ROMInfoCacheAction.KEEP
REFRESH_ALL = ROMInfoCacheAction.REFRESH_ALL
REFRESH_METADATA = ROMInfoCacheAction.REFRESH_METADATA
ENVIRONMENT = RecordEnvironment(
    selection_signature='selection', content_signature='content', plugins=frozendict({'plugins.test:rom': '1'}), version='1.0.0',
)
CRC32 = HashValue(view='rom', algorithm='crc32', value='01234567', size=0x10000)
SHA1 = HashValue(view='rom', algorithm='sha1', value='89' * 20, size=0x10000)

# Defines the helpers that the scripts run in other processes use.
SCRIPT_HEADER = '''
import sys
from pathlib import Path
from frit.core.plugin import ROMInfoCacheAction
from frit.core.rom.cache import *
from frit.core.util import path_fingerprint
directory = Path(sys.argv[1])
cache = ROMDiskCache(
    directory / 'cache-v1.sqlite3', max_size=1 << 30, min_hash_size=0x10000, compression='auto',
    check_environment=lambda *_: ROMInfoCacheAction.KEEP,
)
environment = RecordEnvironment(
    selection_signature='selection', content_signature='content', plugins=frozendict({'plugins.test:rom': '1'}), version='1.0.0',
)
def result(name, *hashes):
    source = directory / name
    return ROMResult(
        path=source, environment=environment, format_id='test', content_key=name.encode(), hashes=hashes,
        dependencies=((source, path_fingerprint(source)),),
    )
def digest(algorithm, value='00'):
    return HashValue(view='rom', algorithm=algorithm, value=value, size=0x10000)
def request(name):
    return LookupRequest(path=directory / name, selection_key=None, content_key=name.encode())
'''


def same_environment(environment: RecordEnvironment, kind: RecordKind, format_id: str) -> ROMInfoCacheAction:
    return KEEP if environment == ENVIRONMENT else REFRESH_ALL


def key(kind: str, name: str) -> bytes:
    return blake2b(f'{kind}:{name}'.encode(), digest_size=16).digest()


def messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]


class Caches:
    '''Opens caches on one database, and closes them at the end of a test.'''
    __slots__ = ('__caches', 'database', 'directory')

    def __init__(self: Self, directory: Path) -> None:
        self.directory = directory
        self.database = directory / 'cache' / 'cache-v1.sqlite3'
        self.__caches: list[ROMDiskCache] = []

    def open(
        self: Self, *, max_size: int = 1 << 30, compression: ROMInfoCompression = 'auto', check: EnvironmentCheck = same_environment,
    ) -> ROMDiskCache:
        cache = ROMDiskCache(
            self.database, max_size=max_size, min_hash_size=0x10000, compression=compression, check_environment=check,
        )
        self.__caches.append(cache)
        return cache

    def close(self: Self) -> None:
        for cache in self.__caches:
            cache.close()

    def source(self: Self, name: str) -> Path:
        path = self.directory / name
        if not path.exists():
            path.touch()
        return path

    def result(self: Self, name: str, *hashes: HashValue, report: SafeInfoProp | None = None, **changes: Any) -> ROMResult:
        '''Return a result with a selection for the file `name`, which is created. A patch for it was looked for, but does not exist.'''
        source = self.source(name)
        patch = source.with_suffix('.ips')
        states = ((source, path_fingerprint(source)), (patch, path_fingerprint(patch)))
        values: dict[str, Any] = {
            'path': source, 'environment': ENVIRONMENT, 'format_id': 'test', 'content_key': key('content', name),
            'dependencies': states[:1], 'hashes': hashes or (CRC32,), 'selection_key': key('selection', name),
            'selection': Selection(format_id='test', member=None, match_level=None, patches=()), 'selection_dependencies': states,
            'variant': b'variant' if report is not None else None, 'report': report,
            'report_dependencies': states if report is not None else (),
        }
        return ROMResult(**(values | changes))

    def store(self: Self, cache: ROMDiskCache, *results: ROMResult) -> None:
        cache.store(results)
        cache.flush()

    def request(self: Self, name: str, *, report: bool = False) -> LookupRequest:
        return LookupRequest(
            path=self.directory / name, selection_key=key('selection', name), content_key=lambda selection: key('content', name),
            variant=b'variant' if report else None,
        )

    def direct(self: Self, name: str) -> LookupRequest:
        return LookupRequest(path=self.directory / name, selection_key=None, content_key=key('content', name))

    def fill(self: Self, names: Iterable[str], *, used: bool = False, report: SafeInfoProp | None = None) -> None:
        '''Store results for files, and look them up again if they should count as used.'''
        names = tuple(names)
        cache = self.open()
        self.store(cache, *(self.result(name, report=report) for name in names))
        if used:
            assert all(found.hashes for found in cache.lookup_many(self.request(name, report=report is not None) for name in names))
        cache.close()

    def sql(self: Self, statement: str, parameters: tuple[object, ...] = ()) -> list[Any]:
        '''Run a statement on the database directly.'''
        with closing(sqlite3.connect(self.database, isolation_level=None)) as db:
            return db.execute(statement, parameters).fetchall()

    def names(self: Self, kind: int = 1) -> set[str]:
        '''Return the names of the files that have records, which are content records by default.'''
        return {os.path.basename(path.decode()) for path, in self.sql('SELECT path FROM record WHERE kind = ?', (kind,))}

    def set_mark(self: Self, name: str, mark: int) -> None:
        self.sql('UPDATE record SET mark = ? WHERE key IN (?, ?)', (mark, key('selection', name), key('content', name)))

    def counters(self: Self) -> dict[str, int]:
        return dict(self.sql('SELECT name, value FROM state'))

    def used_size(self: Self) -> int:
        pages, free = self.sql('PRAGMA page_count')[0][0], self.sql('PRAGMA freelist_count')[0][0]
        return int((pages - free) * 4096)

    def check_counters(self: Self) -> None:
        '''Check that the counters agree with the tables, and that nothing is left of removed records.'''
        counters = self.counters()
        assert counters['records'] == self.sql('SELECT count(*) FROM record')[0][0]
        assert counters['new_records'] == self.sql('SELECT count(*) FROM record WHERE mark = 0')[0][0]
        assert counters['remembered'] == self.sql('SELECT count(*) FROM removed')[0][0]
        assert counters['metadata_size'] == sum(size + cache_module._METADATA_OVERHEAD for size, in self.sql(
            'SELECT length(dependencies) + length(encoding) + length(report) + length(variant) FROM metadata',
        ))
        assert self.sql('SELECT * FROM hash WHERE content NOT IN (SELECT id FROM record)') == []
        assert self.sql('SELECT * FROM metadata WHERE content NOT IN (SELECT id FROM record)') == []


@pytest.fixture
def caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Caches]:
    monkeypatch.setattr(sqlite, '_settings', (None, 0))
    result = Caches(tmp_path)
    yield result
    result.close()


@pytest.fixture
def short_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cache_module, '_LOCK_TIMEOUT', 0.05)


def run(directory: Path, script: str) -> subprocess.CompletedProcess[str]:
    '''Run a script in another process, after the definitions of SCRIPT_HEADER.'''
    return subprocess.run([sys.executable, '-c', SCRIPT_HEADER + script, str(directory)], capture_output=True, text=True, timeout=25)


# Storing and looking up


def test_round_trip(caches: Caches) -> None:
    '''Every part of a result MUST be found again, by the same and by other caches.'''
    report: SafeInfoProp = {'name': 'Game', 1: 'number', '1': 'string', '~1': [1.5, None, True]}
    hashes = (
        CRC32, SHA1,
        replace(CRC32, algorithm='libretro_crc', value='01234567|crc'),
        replace(CRC32, algorithm='retroachievements_hash', value=''),
        replace(CRC32, view='rom/components/Trück 1', value='ABCDEF01'),
        replace(CRC32, view='rom/components/none', value=None),
    )
    selection = Selection(
        format_id='test', member='dir/\udcff.bin', match_level=4, patches=((caches.source('b.ips'), 'ips'), (caches.source('a.bps'), 'bps')),
    )
    cache = caches.open()
    assert cache.lookup(caches.request('game')) == LookupResult()
    assert not caches.database.parent.exists()

    cache.store([caches.result('game', *hashes, report=report, selection=selection)])
    assert cache.lookup(caches.request('game')) == LookupResult()
    cache.flush()
    for current in (cache, caches.open()):
        found = current.lookup(caches.request('game', report=True))
        assert found.selection == selection
        assert found.report == report
        assert set(found.hashes) == {replace(value, size=0) for value in hashes}
        assert current.lookup(caches.request('game')).report is None
    caches.check_counters()


def test_direct_content_key(caches: Caches) -> None:
    '''A content record MUST be found by its key alone, and a function for the key MUST require a selection key.'''
    caches.fill(['game'])
    cache = caches.open()
    request = caches.direct('game')
    assert cache.lookup(request) == LookupResult(hashes=(replace(CRC32, size=0),))
    assert cache.lookup(caches.direct('other')) == LookupResult()
    # The record of another path is never used, even if the keys are the same.
    assert cache.lookup(replace(request, path=caches.directory / 'other')) == LookupResult()
    with pytest.raises(ValueError, match='requires a selection key'):
        cache.lookup(replace(request, content_key=lambda selection: b''))


def test_selection_only(caches: Caches) -> None:
    '''Hashes below the cutoff MUST NOT be stored, and a content record without hashes or metadata MUST NOT exist.'''
    small = replace(CRC32, size=0xffff)
    cache = caches.open()
    caches.store(cache, caches.result('small', small), caches.result('indefinite', small, selection_key=None))
    found = cache.lookup(caches.request('small'))
    assert found.selection is not None
    assert found.hashes == ()
    assert caches.names(0) == {'small'}
    assert caches.names(1) == set()

    caches.store(cache, caches.result('small', small, report={'name': 'Small'}), caches.result('indefinite', selection_key=None))
    assert cache.lookup(caches.request('small', report=True)).report == {'name': 'Small'}
    assert caches.names(0) == {'small'}
    assert caches.names(1) == {'small', 'indefinite'}


def test_metadata_variants(caches: Caches) -> None:
    '''The metadata of each variant MUST be kept apart, and a report without a variant MUST NOT be stored.'''
    cache = caches.open()
    caches.store(
        cache, caches.result('game', report={'name': 'one'}), caches.result('game', SHA1, report={'name': 'two'}, variant=b'other'),
        caches.result('game', report={'name': 'three'}, variant=None),
    )
    request = caches.request('game', report=True)
    assert cache.lookup(request).report == {'name': 'one'}
    assert cache.lookup(replace(request, variant=b'other')).report == {'name': 'two'}
    caches.store(cache, caches.result('game', report={'name': 'changed' * 10}))
    assert cache.lookup(request).report == {'name': 'changed' * 10}
    assert caches.sql('SELECT count(*) FROM metadata') == [(2,)]
    caches.check_counters()


@pytest.mark.parametrize(('compression', 'encoding'), (('auto', 'json'), ('always', 'json-zstd'), ('never', 'json')))
def test_compression(caches: Caches, compression: ROMInfoCompression, encoding: str) -> None:
    '''Metadata MUST be stored as configured, and read whichever way it was stored.'''
    caches.store(caches.open(compression=compression), caches.result('game', report={'name': 'Game'}))
    assert caches.sql('SELECT encoding FROM metadata') == [(encoding,)]
    assert caches.open(compression='never').lookup(caches.request('game', report=True)).report == {'name': 'Game'}


def test_dependency_compression(caches: Caches) -> None:
    '''Dependencies MUST only be compressed if that makes them smaller.'''
    paths = tuple(caches.directory / f'game.{index}' for index in range(20))
    cache = caches.open()
    caches.store(
        cache, caches.result('few', selection_key=None, dependencies=()),
        caches.result('many', selection_key=None, dependencies=tuple((path, path_fingerprint(path)) for path in paths)),
    )
    assert caches.sql('SELECT typeof(dependencies) FROM record ORDER BY id') == [('text',), ('blob',)]
    assert all(found.hashes for found in cache.lookup_many(map(caches.direct, ('few', 'many'))))


def test_lookup_many(caches: Caches, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Results MUST be in the order of the requests, and each file MUST be checked once.'''
    names = [f'game{index}' for index in range(70)]
    caches.fill(names[::2])
    checked: list[str] = []
    current_state = cache_module._current_state

    def record(path: str) -> cache_module._State:
        checked.append(path)
        return current_state(path)

    monkeypatch.setattr(cache_module, '_current_state', record)
    found = caches.open().lookup_many(caches.request(name) for name in names)
    assert [bool(result.hashes) for result in found] == [index % 2 == 0 for index in range(70)]
    assert len(checked) == len(set(checked)) == 70


# Files that change


@pytest.mark.parametrize('change', ('rewritten', 'replaced', 'deleted', 'patch'))
def test_changed_file(caches: Caches, change: str) -> None:
    '''A changed, replaced, or missing file, or one that now exists, MUST make the records that depend on it unusable.'''
    source = caches.source('game')
    os.utime(source, (1_000_000_000, 1_000_000_000))
    caches.fill(['game'])
    if change == 'rewritten':
        os.utime(source, (1_000_000_002, 1_000_000_002))
    elif change == 'replaced':
        # Only the inode differs.
        other = caches.source('other')
        os.utime(other, (1_000_000_000, 1_000_000_000))
        other.replace(source)
    elif change == 'deleted':
        source.unlink()
    else:
        caches.source('game.ips')

    cache = caches.open()
    assert cache.lookup(caches.request('game')) == LookupResult()
    # The content record does not depend on the patch, so it is still found by its key.
    assert bool(cache.lookup(caches.direct('game')).hashes) == (change == 'patch')
    if change == 'deleted':
        return

    # The records are changed in place, and the hashes of the old data are dropped.
    before = caches.sql('SELECT id, key FROM record ORDER BY id')
    caches.store(cache, caches.result('game', SHA1))
    found = cache.lookup(caches.request('game')).hashes
    assert {value.algorithm for value in found} == ({'sha1', 'crc32'} if change == 'patch' else {'sha1'})
    assert caches.sql('SELECT id, key FROM record ORDER BY id') == before


def test_changed_while_read(caches: Caches) -> None:
    '''Nothing MUST be stored if a file changed after its state was recorded, or was seen in two states.'''
    result = caches.result('game')
    changed = caches.source('changed')
    outdated = (changed, path_fingerprint(changed))
    os.utime(changed, (1_000_000_000, 1_000_000_000))
    current = (changed, path_fingerprint(changed))
    caches.store(
        caches.open(), replace(result, dependencies=(outdated,)), replace(result, selection_dependencies=(outdated,)),
        replace(result, variant=b'variant', report={}, report_dependencies=(outdated,)),
        replace(result, dependencies=(current, outdated)),
    )
    assert not caches.database.exists()


def test_archive_and_directory_dependencies(caches: Caches) -> None:
    '''A path in an archive MUST depend on the archive, and a directory on its own state.'''
    archive = caches.source('game.zip')
    os.utime(archive, (1_000_000_000, 1_000_000_000))
    directory = caches.directory / 'set'
    directory.mkdir()
    missing = caches.directory / 'gone' / 'file'
    paths = (archive / 'game.bin', archive / 'game.ips', directory, missing)
    cache = caches.open()
    caches.store(cache, caches.result('game', selection_key=None, dependencies=tuple((path, path_fingerprint(path)) for path in paths)))
    assert cache.lookup(caches.direct('game')).hashes
    # A file in place of a directory that did not exist could be an archive that holds the missing path.
    missing.parent.touch()
    assert not cache.lookup(caches.direct('game')).hashes
    missing.parent.unlink()
    assert cache.lookup(caches.direct('game')).hashes
    os.utime(archive, (1_000_000_002, 1_000_000_002))
    assert not cache.lookup(caches.direct('game')).hashes


def test_no_existing_ancestor(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''A path on a drive that does not exist MUST count as missing.'''
    path = tmp_path / 'file' / 'member'
    path.parent.touch()

    def missing(path: str) -> None:
        raise NotADirectoryError

    monkeypatch.setattr(cache_module.os, 'stat', missing)
    monkeypatch.setattr(cache_module, 'path_fingerprint', lambda path: None)
    assert cache_module._current_state(str(path)) is None
    assert cache_module._recorded_states([(path, None)]) == {str(path): None}


# Environments


def test_environment_actions(caches: Caches) -> None:
    '''The answer for each kind of record MUST decide what is found, and dropping all hashes MUST drop the metadata too.'''
    caches.fill(['game'], report={'name': 'Game'})
    actions: dict[str, ROMInfoCacheAction] = {}
    seen: list[tuple[RecordEnvironment, str]] = []

    def check(environment: RecordEnvironment, kind: RecordKind, format_id: str) -> ROMInfoCacheAction:
        seen.append((environment, format_id))
        return actions.get(kind, KEEP)

    cache = caches.open(check=check)
    request = caches.request('game', report=True)
    for kind, action, expected in (
        ('metadata', KEEP, (True, True, True)), ('metadata', REFRESH_METADATA, (True, True, False)),
        ('metadata', REFRESH_ALL, (True, True, False)), ('content', REFRESH_METADATA, (True, True, True)),
        ('content', REFRESH_ALL, (True, False, False)), ('selection', REFRESH_METADATA, (True, True, True)),
        ('selection', REFRESH_ALL, (False, False, False)),
    ):
        actions = {kind: action}
        found = cache.lookup(request)
        assert (found.selection is not None, bool(found.hashes), found.report is not None) == expected
    assert set(seen) == {(ENVIRONMENT, 'test')}

    # The record is kept while its hashes can be used, and takes the environment of the new ones.
    actions = {'content': REFRESH_METADATA}
    caches.store(cache, caches.result('game', SHA1, environment=replace(ENVIRONMENT, version='1.0.1')))
    assert {value.algorithm for value in cache.lookup(request).hashes} == {'crc32', 'sha1'}
    assert caches.sql('SELECT DISTINCT version FROM record JOIN environment AS e ON e.id = environment') == [('1.0.1',)]
    assert caches.sql('SELECT count(*) FROM metadata') == [(1,)]

    actions = {'content': REFRESH_ALL}
    caches.store(cache, caches.result('game', SHA1))
    actions = {}
    found = cache.lookup(request)
    assert [value.algorithm for value in found.hashes] == ['sha1']
    assert found.report is None
    caches.check_counters()


def test_match_level(caches: Caches) -> None:
    '''A known match level MUST be added to a selection, and MUST NOT be lost to a command that does not know it.'''
    cache = caches.open()
    selection = Selection(format_id='test', member='member', match_level=None, patches=())

    def store(selection: Selection) -> int | None:
        caches.store(cache, caches.result('game', selection=selection))
        found = cache.lookup(caches.request('game')).selection
        assert found is not None
        return found.match_level

    assert store(selection) is None
    assert store(replace(selection, match_level=3)) == 3
    assert store(selection) == 3
    assert store(replace(selection, member='other')) is None
    assert store(replace(selection, match_level=3)) == 3
    # The level that was found for the old file does not apply to a new one.
    os.utime(caches.directory / 'game', (1_000_000_000, 1_000_000_000))
    assert store(selection) is None


# Special hashes


def test_playlist(caches: Caches) -> None:
    '''The identifiers of a playlist MUST be stored whatever their size is, and depend on its first entry and the priorities.'''
    entry = caches.source('disc.chd')
    os.utime(entry, (1_000_000_000, 1_000_000_000))
    small = replace(CRC32, size=10)
    identifiers = (
        replace(small, algorithm='retroachievements_hash', value='ab' * 16), replace(small, algorithm='libretro_crc', value='00000000|crc'),
    )
    signature = 'selection'

    def check(environment: RecordEnvironment, kind: RecordKind, format_id: str) -> ROMInfoCacheAction:
        return KEEP if kind == 'selection' or environment.selection_signature == signature else REFRESH_ALL

    def store() -> None:
        # Another command has stored the record without the identifiers, and does not know of the first entry.
        first = caches.result('game.m3u', format_id='m3u')
        dependencies = (*first.dependencies, (entry, path_fingerprint(entry)))
        caches.store(
            cache, first, replace(first, hashes=(small, *identifiers), dependencies=dependencies),
            caches.result('unknown', small, *identifiers), caches.result('small', small, *identifiers, format_id='nes'),
        )

    cache = caches.open(check=check)
    store()
    found = cache.lookup(caches.request('game.m3u')).hashes
    assert {value.algorithm for value in found} == {'crc32', 'retroachievements_hash', 'libretro_crc'}
    assert caches.names() == {'game.m3u'}
    os.utime(entry, (1_000_000_002, 1_000_000_002))
    assert cache.lookup(caches.request('game.m3u')).hashes == ()
    store()
    assert cache.lookup(caches.request('game.m3u')).hashes
    signature = 'other'
    assert cache.lookup(caches.request('game.m3u')).hashes == ()


def test_container_checksums(caches: Caches) -> None:
    '''Checksums of a container MUST be stored whatever their size is, with whether they are valid if that is known.'''
    small = replace(SHA1, size=0)
    checksums = (
        replace(small, view='container/sha1', valid=True), replace(small, view='container/raw-sha1', value='12' * 20, valid=False),
        replace(small, view='parts/1/container/crc', algorithm='crc32', value='01234567'),
    )
    cache = caches.open()
    caches.store(cache, caches.result('game.chd', *checksums, replace(small, view='rom/components/container/a')))
    assert set(cache.lookup(caches.request('game.chd')).hashes) == set(checksums)
    # An existing value is kept.
    caches.store(cache, caches.result('game.chd', replace(checksums[0], valid=None)))
    assert set(cache.lookup(caches.request('game.chd')).hashes) == set(checksums)
    assert not cache_module._is_container_view('')


def test_unencodable_component(caches: Caches) -> None:
    '''A component whose name SQLite cannot hold MUST NOT keep other results from being stored.'''
    caches.store(caches.open(), caches.result('broken', replace(CRC32, view='rom/components/\udcff')), caches.result('game'))
    assert caches.names() == {'game'}


# Marks


def test_hits_seldom_write(caches: Caches) -> None:
    '''Only the first hit on an entry MUST write, and MUST make it a used one with a mark.'''
    names = [f'game{index}' for index in range(16)]
    caches.fill(names, report={'name': 'Game'})
    requests = [caches.request(name, report=True) for name in names]
    assert caches.sql('SELECT DISTINCT mark FROM record') == [(0,)]
    assert caches.sql('SELECT DISTINCT mark FROM metadata') == [(1,)]
    cache = caches.open()
    cache.lookup_many(requests[:4])
    assert caches.sql('SELECT DISTINCT mark FROM record') == [(0,)]
    # This reaches 32 marks.
    cache.lookup_many(requests[:12])
    assert caches.sql('SELECT count(*) FROM record WHERE mark = 2') == [(24,)]
    cache.lookup_many(requests)
    cache.flush()
    assert caches.sql('SELECT DISTINCT mark FROM record') == caches.sql('SELECT DISTINCT mark FROM metadata') == [(2,)]
    caches.check_counters()

    with closing(sqlite3.connect(caches.database)) as db:
        version = db.execute('PRAGMA data_version').fetchone()
        for current in (cache, caches.open()):
            assert all(found.report for found in current.lookup_many(requests))
            current.flush()
        assert db.execute('PRAGMA data_version').fetchone() == version


def test_changed_in_place_keeps_state(caches: Caches) -> None:
    '''A record that is changed in place MUST stay new or used as it was.'''
    caches.fill(['marked', 'used'], used=True)
    caches.set_mark('used', 1)
    caches.fill(['new'])
    before = caches.sql('SELECT id, key, mark FROM record ORDER BY id')
    assert [mark for _, _, mark in before] == [2, 2, 1, 1, 0, 0]
    updated = replace(ENVIRONMENT, version='1.0.1')
    caches.store(
        caches.open(check=lambda *_: REFRESH_ALL),
        *(caches.result(name, SHA1, environment=updated) for name in ('used', 'new', 'marked')),
    )
    assert caches.sql('SELECT id, key, mark FROM record ORDER BY id') == before
    assert caches.sql('SELECT DISTINCT algorithm FROM hash') == [('sha1',)]
    caches.check_counters()


# Removing entries


def test_new_before_used(caches: Caches, monkeypatch: pytest.MonkeyPatch) -> None:
    '''New records MUST be removed first while there are many, and both kinds of key MUST be remembered.'''
    # The size is only checked between steps, and one of the usual size would remove a third of a cache this small.
    monkeypatch.setattr(cache_module, '_SCAN_ROWS', 4)
    used = {f'used{index}' for index in range(100)}
    caches.fill(sorted(used), used=True)
    limit = caches.used_size()
    cache = caches.open(max_size=limit)
    others = [f'other{index:03}' for index in range(200)]
    caches.store(cache, *map(caches.result, others))
    names = caches.names()
    # Used records also make room for remembered keys and a tenth of new records, but most of them MUST stay.
    assert len(names & used) > 50
    assert 0 < len(names - used) < 30
    assert others[-1] in names
    assert caches.used_size() < limit * 1.05
    caches.check_counters()

    # When records are stored again whose keys are remembered, they count as used at once.
    again = [name for name in others if name not in names][-1]
    keys = (key('selection', again), key('content', again))
    assert caches.sql('SELECT count(*) FROM removed WHERE key IN (?, ?)', tuple(value[:8] for value in keys)) == [(2,)]
    caches.store(caches.open(), caches.result(again))
    assert caches.sql('SELECT mark FROM record WHERE key IN (?, ?)', keys) == [(1,), (1,)]
    assert caches.sql('SELECT count(*) FROM removed WHERE key IN (?, ?)', tuple(value[:8] for value in keys)) == [(0,)]
    caches.check_counters()


def test_used_before_marked(caches: Caches) -> None:
    '''CLOCK MUST remove used records without a mark before those with one, together with their metadata.'''
    names = [f'game{index:03}' for index in range(100)]
    caches.fill(names, used=True, report={'name': 'Game' * 50})
    unmarked = set(names[50:70])
    for name in unmarked:
        caches.set_mark(name, 1)
    caches.store(caches.open(max_size=caches.used_size()), caches.result('new'))
    remaining = caches.names()
    assert 'new' in remaining
    assert set(names) - remaining
    assert set(names) - remaining <= unmarked
    # Keys are only remembered for new records.
    counters = caches.counters()
    assert counters['remembered'] == 0
    assert caches.sql('SELECT max(mark) FROM record WHERE id <= ?', (counters['clock_position'],)) == [(1,)]
    caches.check_counters()


def test_step_limit_and_rounds(caches: Caches, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Each write MUST look at a limited number of records, and a round MUST end at the last record of when it began.'''
    monkeypatch.setattr(cache_module, '_STEP_LIMIT', 50)
    caches.fill([f'game{index:03}' for index in range(100)], used=True)
    limit = caches.used_size()
    cache = caches.open(max_size=limit)

    def store(name: str) -> tuple[int, int]:
        caches.store(cache, caches.result(name))
        caches.check_counters()
        counters = caches.counters()
        return counters['clock_position'], counters['clock_end']

    # The first round covers the 200 old records and the 2 of the first write. All of them have a mark at first.
    assert [store(f'new{index}') for index in range(4)] == [(50, 202), (100, 202), (150, 202), (200, 202)]
    assert len(caches.names()) == 104
    assert caches.counters()['removing'] == 1
    # The records that were added since then are not looked at, and the next round comes back to the old ones.
    assert store('new4') == (48, 210)
    assert len(caches.names()) == 105 - 24
    while caches.counters()['removing']:
        store('new5')
    assert caches.used_size() < limit * 0.95


def test_ids_are_not_reused(caches: Caches) -> None:
    '''The id of a removed record MUST NOT be used again, so that a mark that is saved late cannot reach another record.'''
    caches.fill(['old'])
    cache = caches.open()
    cache.lookup(caches.request('old'))
    for statement in ('DELETE FROM record', 'DELETE FROM hash', 'UPDATE state SET value = 0'):
        caches.sql(statement)
    caches.fill(['new'])
    cache.flush()
    assert caches.sql('SELECT id, mark FROM record ORDER BY id') == [(3, 0), (4, 0)]
    caches.check_counters()


def test_metadata_limit(caches: Caches) -> None:
    '''Metadata MUST be removed by itself when it reaches half of the limit, starting with rows without a mark.'''
    caches.fill([f'game{index:03}' for index in range(200)], used=True, report={'name': 'Game' * 500})
    caches.sql('UPDATE metadata SET mark = 1 WHERE id % 2 = 0')
    # The estimated size of the metadata is set higher, so that only its own limit is reached.
    limit = caches.used_size() * 4
    caches.sql("UPDATE state SET value = ? WHERE name = 'metadata_size'", (limit // 2,))
    caches.store(caches.open(max_size=limit), caches.result('new', report={'name': 'New'}))
    assert len(caches.names()) == 201
    counters = caches.counters()
    assert counters['removing'] == 0
    assert caches.sql('SELECT count(*) FROM metadata WHERE id % 2 = 1')[0][0] >= 100
    assert caches.sql('SELECT count(*) FROM metadata')[0][0] < 200
    assert caches.sql('SELECT count(*) FROM metadata WHERE mark = 1 AND id <= ?', (counters['metadata_position'],))[0][0] > 0


def test_tiny_limit(caches: Caches) -> None:
    '''A limit that cannot be reached MUST NOT keep a write from ending.'''
    caches.store(caches.open(max_size=1), caches.result('game', report={'name': 'Game'}))
    assert caches.names() == set()
    caches.check_counters()


def test_wrong_counters(caches: Caches) -> None:
    '''Wrong counters MUST NOT keep a write from ending, and invalid ones MUST be ignored.'''
    caches.fill(['game'], used=True)
    for name, value in (('new_records', 1000), ('clock_end', 'x'), ('metadata_size', -5), ('new_position', 1000)):
        caches.sql('UPDATE state SET value = ? WHERE name = ?', (value, name))
    caches.store(caches.open(max_size=1), caches.result('other', selection_key=None))
    # The wrong position hides the new record.
    assert caches.names() == {'other'}
    assert min(caches.counters().values()) == 0


def test_remembered_keys_are_limited(caches: Caches) -> None:
    '''No more keys than records MUST be remembered, and the oldest MUST be forgotten first.'''
    caches.fill([f'used{index}' for index in range(20)], used=True)
    caches.sql('INSERT INTO removed (key) SELECT randomblob(8) FROM record')
    caches.sql("UPDATE state SET value = (SELECT count(*) FROM removed) WHERE name = 'remembered'")
    cache = caches.open(max_size=caches.used_size())
    caches.store(cache, *(caches.result(f'new{index}') for index in range(30)))
    caches.check_counters()
    counters = caches.counters()
    assert 0 < counters['remembered'] <= counters['records']
    assert caches.sql('SELECT min(id) FROM removed')[0][0] > 1


# Damaged entries and databases


@pytest.mark.parametrize(('statement', 'expected'), (
    ("UPDATE record SET dependencies = x'00' WHERE kind = 0", ()),
    ('UPDATE record SET dependencies = 1 WHERE kind = 0', ()),
    ('''UPDATE record SET dependencies = '[["/a",[1,2,3,"4"]]]' WHERE kind = 0''', ()),
    ('''UPDATE record SET dependencies = '[["relative",null]]' WHERE kind = 0''', ()),
    ('''UPDATE record SET patches = '[["/a",1]]' WHERE kind = 0''', ()),
    ("UPDATE record SET patches = CAST(x'ff' AS TEXT) WHERE kind = 0", ()),
    ("UPDATE record SET match_level = 'high' WHERE kind = 0", ()),
    ("UPDATE record SET member = 'text' WHERE kind = 0", ()),
    ("UPDATE record SET dependencies = '{}' WHERE kind = 0", ()),
    ('''UPDATE record SET dependencies = '""' WHERE kind = 1''', ('selection',)),
    ("UPDATE metadata SET dependencies = '{}'", ('selection', 'hashes')),
    ("UPDATE record SET patches = '{}' WHERE kind = 0", ()),
    ('UPDATE record SET mark = 3 WHERE kind = 0', ()),
    ('UPDATE record SET mark = -1 WHERE kind = 1', ('selection',)),
    ('UPDATE metadata SET mark = 0', ('selection', 'hashes')),
    ('UPDATE metadata SET mark = 3', ('selection', 'hashes')),
    ('UPDATE record SET kind = 1 WHERE kind = 0', ()),
    ("UPDATE record SET path = 'text' WHERE kind = 1", ('selection',)),
    ('UPDATE record SET environment = 100 WHERE kind = 1', ('selection',)),
    ('UPDATE hash SET value = 1.5', ('selection',)),
    ('UPDATE hash SET valid = 5', ('selection',)),
    ("UPDATE metadata SET report = x'00', encoding = 'json-zstd'", ('selection', 'hashes')),
    ("UPDATE metadata SET encoding = 'other'", ('selection', 'hashes')),
    ("UPDATE metadata SET encoding = 'json', report = '[]'", ('selection', 'hashes')),
    ('UPDATE metadata SET report = 5', ('selection', 'hashes')),
    ("UPDATE environment SET plugins = '[]'", ()),
))
def test_damaged_entry(caches: Caches, statement: str, expected: tuple[str, ...]) -> None:
    '''A damaged entry MUST count as not found, and be dropped with the next write.'''
    caches.fill(['game'], report={'name': 'Game'})
    caches.sql(statement)
    cache = caches.open()

    def parts() -> tuple[str, ...]:
        result = cache.lookup(caches.request('game', report=True))
        values = {'selection': result.selection, 'hashes': result.hashes, 'report': result.report}
        return tuple(name for name, value in values.items() if value)

    def ids() -> tuple[list[object], list[object]]:
        return caches.sql('SELECT id FROM record'), caches.sql('SELECT id FROM metadata')

    before = ids()
    assert parts() == expected
    assert ids() == before
    cache.flush()
    assert ids() != before
    caches.sql("DELETE FROM environment WHERE plugins = '[]'")
    caches.store(cache, caches.result('game', report={'name': 'Game'}))
    assert parts() == ('selection', 'hashes', 'report')


def test_damaged_entry_replaced_meanwhile(caches: Caches) -> None:
    '''A damaged entry MUST NOT be dropped if it was replaced or removed since it was found.'''
    caches.fill(['repaired', 'removed'], report={'name': 'Game'})
    cache = caches.open()
    request = replace(caches.direct('repaired'), variant=b'variant')
    caches.sql("UPDATE metadata SET encoding = 'other'")
    assert cache.lookup(request).report is None
    caches.sql('UPDATE hash SET valid = 5')
    assert cache.lookup(request).hashes == ()
    assert cache.lookup(caches.direct('removed')).hashes == ()
    caches.sql("UPDATE record SET patches = '' WHERE kind = 0")
    assert cache.lookup(caches.request('repaired')).selection is None

    caches.sql("UPDATE metadata SET encoding = 'json'")
    caches.sql('UPDATE hash SET valid = NULL')
    caches.sql("UPDATE record SET patches = '[]' WHERE kind = 0")
    caches.sql('DELETE FROM record WHERE key = ?', (key('content', 'removed'),))
    cache.flush()
    assert cache.lookup(request).report == {'name': 'Game'}
    assert cache.lookup(caches.request('repaired')).hashes


def test_damaged_entry_of_replaced_database(caches: Caches) -> None:
    '''A damaged entry MUST NOT be dropped from a database that has replaced the one it was found in.'''
    caches.fill(['game'])
    caches.sql('UPDATE hash SET valid = 5')
    cache = caches.open()

    def content_key(selection: Selection) -> bytes:
        setattr(cache, '_ROMDiskCache__generation', 1)
        return key('content', 'game')

    assert cache.lookup(replace(caches.request('game'), content_key=content_key)).hashes == ()
    cache.flush()
    assert caches.names() == {'game'}


def test_store_over_damaged_entry(caches: Caches) -> None:
    '''A damaged record that was not looked up MUST be replaced when its key is stored.'''
    caches.fill(['game'])
    caches.sql('UPDATE record SET dependencies = 1')
    caches.fill(['game'], used=True)
    caches.check_counters()


@pytest.mark.parametrize('operation', ('lookup', 'store'))
@pytest.mark.parametrize('damage', ('data', 'version', 'tables', 'foreign'))
def test_damaged_database(caches: Caches, caplog: pytest.LogCaptureFixture, operation: str, damage: str) -> None:
    '''A damaged database MUST be replaced, with one warning, and the results that were being stored MUST be kept.'''
    caches.fill(['old'])
    if damage == 'data':
        caches.database.write_bytes(b'This is not a database. ' * 1000)
    elif damage == 'version':
        caches.sql('PRAGMA user_version = 2')
    elif damage == 'tables':
        caches.sql('DROP TABLE hash')
    else:
        caches.database.unlink()
        caches.sql('CREATE TABLE record (id INTEGER)')
    cache = caches.open()
    if operation == 'lookup':
        assert cache.lookup(caches.request('old')).hashes == ()
    caches.store(cache, caches.result('game'))
    assert messages(caplog) == [f'{caches.database}: The ROM cache was damaged, and has been replaced with an empty one']
    assert cache.lookup(caches.request('game')).hashes
    assert caches.names() == {'game'}


@pytest.mark.usefixtures('short_timeout')
@pytest.mark.parametrize('user', ('process', 'thread'))
def test_damaged_database_in_use(caches: Caches, caplog: pytest.LogCaptureFixture, user: str) -> None:
    '''A damaged database MUST NOT be deleted while something else uses it. The cache MUST then be turned off, with one warning.'''
    caches.fill(['old'], used=True)
    cache = caches.open()
    started, finish = Event(), Event()

    def blocked(selection: Selection) -> bytes:
        started.set()
        finish.wait(20)
        return b''

    # A lock held by another object acts like that of another process.
    other = FileLock(caches.database.with_suffix('.users'), shared=True)
    thread = Thread(target=lambda: cache.lookup(replace(caches.request('old'), content_key=blocked)))
    if user == 'process':
        other.acquire()
    else:
        thread.start()
        assert started.wait(20)
    caches.sql('ALTER TABLE hash RENAME TO other')
    try:
        assert cache.lookup(caches.request('old')) == LookupResult()
        caches.store(cache, caches.result('game'))
        assert cache.lookup(caches.request('game')) == LookupResult()
    finally:
        finish.set()
        other.release()
        if user == 'thread':
            thread.join()
    assert len(messages(caplog)) == 1
    assert 'cannot be replaced while something else is using it' in caplog.text
    assert caches.sql('SELECT count(*) FROM other') == [(1,)]
    assert getattr(cache, '_ROMDiskCache__idle') == []


def test_database_replaced_by_another_process(caches: Caches, caplog: pytest.LogCaptureFixture) -> None:
    '''A database that another process has replaced since the damage was found MUST be kept.'''
    caches.fill(['game'])
    cache = caches.open()
    broken = sqlite3.DatabaseError('damaged')
    broken.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
    handle = getattr(cache, '_ROMDiskCache__handle')
    handle(broken, 0)
    assert cache.lookup(caches.request('game')).hashes
    # Another thread that found the same damage has nothing left to do.
    handle(broken, 0)
    assert cache.lookup(caches.request('game')).hashes
    assert messages(caplog) == []
    # If damage is found again, the check has missed it.
    handle(broken, 1)
    assert cache.lookup(caches.request('game')) == LookupResult()
    assert len(messages(caplog)) == 1


def test_replaced_during_lookup(caches: Caches) -> None:
    '''Marks for records of a database that was replaced since they were read MUST NOT be saved in the new one.'''
    caches.fill(['old'])
    replaced = False

    def check(environment: RecordEnvironment, kind: RecordKind, format_id: str) -> ROMInfoCacheAction:
        nonlocal replaced
        if not replaced:
            replaced = True
            caches.sql('DROP TABLE hash')
            getattr(cache, '_ROMDiskCache__handle')(cache_module._Damaged('test'), 0)
            # The new records have the same ids as the old ones.
            caches.fill(['new'])
        return KEEP

    cache = caches.open(check=check)
    assert cache.lookup(caches.request('old')).hashes
    cache.flush()
    assert caches.names() == {'new'}
    assert caches.sql('SELECT id, mark FROM record ORDER BY id') == [(1, 0), (2, 0)]
    caches.check_counters()


def test_turned_off_during_lookup(caches: Caches) -> None:
    '''Marks MUST NOT be kept if another thread turned the cache off since the records were read.'''
    caches.fill(['game'])

    def check(environment: RecordEnvironment, kind: RecordKind, format_id: str) -> ROMInfoCacheAction:
        getattr(cache, '_ROMDiskCache__turn_off')('test')
        return KEEP

    cache = caches.open(check=check)
    assert cache.lookup(caches.request('game')).hashes
    assert not getattr(cache, '_ROMDiskCache__marks')


def test_damaged_again_after_storing(caches: Caches, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Damage that is found after other results were stored MUST be handled like the first, instead of turning the cache off.'''
    store = cache_module._Transaction.store
    calls = 0

    def fail(self: cache_module._Transaction, prepared: Any) -> None:
        nonlocal calls
        calls += 1
        if calls in (1, 3):
            raise cache_module._Damaged('broken')
        store(self, prepared)

    monkeypatch.setattr(cache_module._Transaction, 'store', fail)
    cache = caches.open()
    cache.store([caches.result('first'), caches.result('second')])
    # The same call writes each of them in a transaction of its own.
    monkeypatch.setattr(cache_module, '_BATCH', 1)
    cache.flush()
    assert calls == 4
    assert cache.lookup(caches.request('second')).hashes


def test_damaged_while_storing(caches: Caches, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The cache MUST be turned off if storing the same results finds damage in the new database too.'''
    def fail(*args: object) -> None:
        raise cache_module._Damaged('broken again')

    monkeypatch.setattr(cache_module._Transaction, 'store', fail)
    caches.store(caches.open(), caches.result('game'))
    assert messages(caplog) == [f'{caches.database}: Continuing without the ROM cache: broken again']


def test_damaged_database_cannot_be_checked(caches: Caches, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The cache MUST be turned off if a damaged database cannot be checked or deleted.'''
    caches.fill(['game'])
    caches.sql('DROP TABLE hash')

    def fail(path: Path) -> bool:
        raise PermissionError('not allowed')

    monkeypatch.setattr(cache_module, '_check_database', fail)
    assert caches.open().lookup(caches.request('game')) == LookupResult()
    assert len(messages(caplog)) == 1
    assert 'cannot be replaced: not allowed' in caplog.text


def test_check_database_error(tmp_path: Path) -> None:
    '''An error that says nothing about damage MUST NOT make a database count as damaged.'''
    with pytest.raises(sqlite3.OperationalError, match='unable to open'):
        cache_module._check_database(tmp_path)


# Other errors


def test_full_disk(caches: Caches, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A full disk MUST turn the cache off with one warning that names it.'''
    caches.fill(['old'], used=True)
    cache = caches.open()
    error = sqlite3.OperationalError('database or disk is full')
    error.sqlite_errorcode = sqlite3.SQLITE_FULL

    def fail(*args: object) -> None:
        raise error

    monkeypatch.setattr(cache_module._Transaction, 'store', fail)
    caches.store(cache, caches.result('game'))
    caches.store(cache, caches.result('game'))
    assert cache.lookup(caches.request('old')) == LookupResult()
    assert messages(caplog) == [f'{caches.database}: Continuing without the ROM cache: database or disk is full']
    assert caches.names() == {'old'}


def test_unusable_directory(caches: Caches, caplog: pytest.LogCaptureFixture) -> None:
    '''A directory that cannot be created MUST turn the cache off with one warning.'''
    caches.database.parent.touch()
    cache = caches.open()
    assert cache.lookup(caches.request('game')) == LookupResult()
    caches.store(cache, caches.result('game'))
    assert len(messages(caplog)) == 1
    assert str(caches.database) in caplog.text


def test_read_only_directory(caches: Caches, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A lock file that cannot be opened MUST turn the cache off with one warning, also for lookups.'''
    caches.fill(['game'])

    def fail(self: FileLock, **kwargs: object) -> bool:
        raise PermissionError('read-only')

    monkeypatch.setattr(FileLock, 'acquire', fail)
    assert caches.open().lookup(caches.request('game')) == LookupResult()
    assert len(messages(caplog)) == 1


def test_turned_off_once(caches: Caches, caplog: pytest.LogCaptureFixture) -> None:
    '''The cache MUST only be turned off once, and connections in use at that time MUST be closed afterwards.'''
    caches.fill(['game'])
    cache = caches.open()

    def content_key(selection: Selection) -> bytes:
        getattr(cache, '_ROMDiskCache__turn_off')('first')
        getattr(cache, '_ROMDiskCache__turn_off')('second')
        return key('content', 'game')

    assert cache.lookup(replace(caches.request('game'), content_key=content_key)).hashes
    assert messages(caplog) == [f'{caches.database}: Continuing without the ROM cache: first']
    assert getattr(cache, '_ROMDiskCache__idle') == []


# Locks


@pytest.mark.usefixtures('short_timeout')
def test_lock_held(caches: Caches, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''While the lock is not available, results and marks MUST be kept, except the oldest results if there are too many.'''
    monkeypatch.setattr(cache_module, '_MAX_HELD', 40)
    caches.fill(['old'])
    cache = caches.open()
    assert cache.lookup(caches.request('old')).hashes
    names = [f'game{index:03}' for index in range(50)]
    with FileLock(caches.database.with_suffix('.lock')):
        cache.store(map(caches.result, names))
        assert messages(caplog) == []
        cache.flush()
        cache.flush()
        assert len(messages(caplog)) == 1
        # Reading does not need the lock, even in a process that was not using the cache before.
        assert cache.lookup(caches.request('old')).hashes
        assert caches.open().lookup(caches.request('old')).hashes
    assert caches.names() == {'old'}
    assert caches.sql('SELECT DISTINCT mark FROM record') == [(0,)]
    cache.flush()
    assert caches.names() == {'old', *names[10:]}
    assert caches.sql('SELECT mark FROM record WHERE key = ?', (key('content', 'old'),)) == [(2,)]
    caches.check_counters()


@pytest.mark.usefixtures('short_timeout')
def test_lock_held_during_creation(caches: Caches) -> None:
    '''A database without tables MUST NOT be used while another process may be creating or replacing it.'''
    caches.database.parent.mkdir()
    caches.database.touch()
    cache = caches.open()
    with FileLock(caches.database.with_suffix('.lock')):
        assert cache.lookup(caches.request('game')) == LookupResult()
    with FileLock(caches.database.with_suffix('.users')):
        caches.store(cache, caches.result('game'))
    assert caches.database.stat().st_size == 0
    cache.flush()
    assert cache.lookup(caches.request('game')).hashes


def test_prepared_by_another_thread(caches: Caches, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A thread that cannot lock the database MUST use the preparations that another one has finished in the meantime.'''
    caches.fill(['game'])
    cache = caches.open()

    def fail(self: FileLock, **kwargs: object) -> bool:
        monkeypatch.undo()
        assert cache.lookup(caches.request('game')).hashes
        return False

    monkeypatch.setattr(FileLock, 'acquire', fail)
    assert cache.lookup(caches.request('game')).hashes
    assert len(getattr(cache, '_ROMDiskCache__idle')) == 1


def test_put_back_when_full(caches: Caches, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The limit for results held in memory MUST also apply to those that could not be written.'''
    monkeypatch.setattr(cache_module, '_MAX_HELD', 3)
    cache = caches.open()
    cache.store(map(caches.result, 'abc'))

    def fail(self: FileLock, **kwargs: object) -> bool:
        # Another thread stores a result while this one is waiting.
        cache.store([caches.result('d')])
        return False

    with monkeypatch.context() as patch:
        patch.setattr(FileLock, 'acquire', fail)
        cache.flush()
    cache.flush()
    assert caches.names() == {'b', 'c', 'd'}


def test_turned_off_while_writing(caches: Caches, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Results MUST NOT be kept if another thread turned the cache off while they were being written.'''
    cache = caches.open()

    def fail(self: FileLock, **kwargs: object) -> bool:
        getattr(cache, '_ROMDiskCache__turn_off')('test')
        return False

    with monkeypatch.context() as patch:
        patch.setattr(FileLock, 'acquire', fail)
        caches.store(cache, caches.result('game'))
    assert not getattr(cache, '_ROMDiskCache__results')


def test_reading_needs_no_lock(caches: Caches) -> None:
    '''In WAL mode, a hit MUST NOT wait for a process that is writing.'''
    caches.fill(['game'], used=True)
    cache = caches.open()
    cache.lookup(caches.request('game'))
    with closing(sqlite3.connect(caches.database, isolation_level=None)) as db, FileLock(caches.database.with_suffix('.lock')):
        db.execute('BEGIN IMMEDIATE').close()
        db.execute('DELETE FROM hash').close()
        assert cache.lookup(caches.request('game')).hashes
        db.execute('ROLLBACK').close()


def test_record_removed_during_lookup(caches: Caches) -> None:
    '''A lookup MUST read all records of a ROM as they were when it began.'''
    caches.fill(['game'], report={'name': 'Game'})

    def content_key(selection: Selection) -> bytes:
        for statement in ('DELETE FROM record', 'DELETE FROM hash', 'DELETE FROM metadata'):
            caches.sql(statement)
        return key('content', 'game')

    cache = caches.open()
    found = cache.lookup(replace(caches.request('game', report=True), content_key=content_key))
    assert found.selection is not None and found.hashes and found.report
    assert cache.lookup(caches.request('game')) == LookupResult()
    # The marks of records that are gone do nothing.
    cache.flush()
    assert caches.counters()['new_records'] == 2


def test_busy_database(caches: Caches, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A database that is locked by something else MUST be tried again later, for reading and for writing.'''
    monkeypatch.setattr(sqlite, '_settings', ('DELETE', 0))
    connect = sqlite.connect
    monkeypatch.setattr(cache_module, 'connect', lambda path, **options: connect(path, timeout=0.05, **options))
    caches.fill(['old'], used=True)
    cache = caches.open()
    cache.lookup(caches.request('old'))
    with closing(sqlite3.connect(caches.database, isolation_level=None)) as db:
        db.execute('BEGIN EXCLUSIVE').close()
        assert cache.lookup(caches.request('old')) == LookupResult()
        caches.store(cache, caches.result('game'))
        db.execute('ROLLBACK').close()
    cache.flush()
    assert all(result.hashes for result in cache.lookup_many(map(caches.request, ('old', 'game'))))


def test_connection_error(caches: Caches, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''A thread that cannot open a connection MUST turn the cache off, and MUST NOT count as using one.'''
    caches.fill(['game'])
    cache = caches.open()

    def fail(*args: object, **options: object) -> None:
        raise OSError('too many open files')

    def content_key(selection: Selection) -> bytes:
        monkeypatch.setattr(cache_module, 'connect', fail)
        # The only open connection is in use, so this needs another one.
        cache.lookup(caches.request('game'))
        return b''

    cache.lookup(replace(caches.request('game'), content_key=content_key))
    assert messages(caplog) == [f'{caches.database}: Continuing without the ROM cache: too many open files']
    assert getattr(cache, '_ROMDiskCache__active') == 0


def test_connection_setup_error(caches: Caches, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''A connection that cannot be set up MUST be closed.'''
    opened: list[sqlite3.Connection] = []
    connect = sqlite.connect

    class Broken(sqlite._Connection):
        __slots__ = ()

        def execute(self: Self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
            if sql == 'PRAGMA synchronous = NORMAL':
                raise sqlite3.OperationalError('broken')
            return super().execute(sql, parameters)

    def record(path: Path, **options: Any) -> sqlite3.Connection:
        opened.append(connect(path, **options))
        return opened[-1]

    monkeypatch.setattr(sqlite, '_Connection', Broken)
    monkeypatch.setattr(cache_module, 'connect', record)
    caches.store(caches.open(), caches.result('game'))
    assert messages(caplog) == [f'{caches.database}: Continuing without the ROM cache: broken']
    with pytest.raises(sqlite3.ProgrammingError, match='closed'):
        opened[-1].execute('SELECT 1')


def test_interrupted_lookup(caches: Caches, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A connection MUST be rolled back after any exception, and MUST NOT be used again if this fails.'''
    caches.fill(['game'])
    cache = caches.open()
    execute = sqlite._Connection.execute

    class Interrupted(Exception):
        pass

    def content_key(selection: Selection) -> bytes:
        raise Interrupted

    def fail(self: sqlite._Connection, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
        if sql == 'ROLLBACK':
            raise sqlite3.OperationalError('broken')
        return execute(self, sql, parameters)

    request = replace(caches.request('game'), content_key=content_key)
    with pytest.raises(Interrupted):
        cache.lookup(request)
    db, = getattr(cache, '_ROMDiskCache__idle')
    assert not db.in_transaction
    with monkeypatch.context() as patch, pytest.raises(Interrupted):
        patch.setattr(sqlite._Connection, 'execute', fail)
        cache.lookup(request)
    assert getattr(cache, '_ROMDiskCache__idle') == []
    assert cache.lookup(caches.request('game')).hashes


# Connections and journal modes


@pytest.mark.parametrize(('mode', 'expected'), ((None, ('wal', 1)), ('DELETE', ('delete', 2))))
def test_journal_mode(caches: Caches, monkeypatch: pytest.MonkeyPatch, mode: sqlite.JournalMode | None, expected: tuple[str, int]) -> None:
    '''The database MUST use WAL unless the user chose another mode, and relax synchronization only with WAL.'''
    monkeypatch.setattr(sqlite, '_settings', (mode, 0))
    cache = caches.open()
    caches.store(cache, caches.result('game'))
    db, = getattr(cache, '_ROMDiskCache__idle')
    assert (db.execute('PRAGMA journal_mode').fetchone()[0], db.execute('PRAGMA synchronous').fetchone()[0]) == expected
    assert db.execute('PRAGMA page_size').fetchone() == (4096,)
    assert not db.optimize
    cache.close()
    # The mode is changed when the setting changes.
    monkeypatch.setattr(sqlite, '_settings', ('DELETE' if mode is None else None, 0))
    assert caches.open().lookup(caches.request('game')).hashes
    assert caches.sql('PRAGMA journal_mode') == [('delete' if mode is None else 'wal',)]


@pytest.mark.parametrize('mode', ('TRUNCATE', 'PERSIST'))
def test_journal_mode_of_later_connections(caches: Caches, monkeypatch: pytest.MonkeyPatch, mode: sqlite.JournalMode) -> None:
    '''Every connection MUST use the mode that the user chose, as the database only stores whether it uses WAL.'''
    monkeypatch.setattr(sqlite, '_settings', (mode, 0))
    caches.fill(['game'])
    cache = caches.open()

    def content_key(selection: Selection) -> bytes:
        cache.lookup(caches.request('game'))
        return key('content', 'game')

    cache.lookup(replace(caches.request('game'), content_key=content_key))
    connections = getattr(cache, '_ROMDiskCache__idle')
    assert [db.execute('PRAGMA journal_mode').fetchone()[0] for db in connections] == [mode.lower()] * 2


@pytest.mark.usefixtures('short_timeout')
def test_journal_mode_needs_lock(caches: Caches, monkeypatch: pytest.MonkeyPatch) -> None:
    '''No connection MUST switch the database to WAL without holding the lock file.'''
    monkeypatch.setattr(sqlite, '_settings', ('DELETE', 0))
    caches.fill(['game'])
    monkeypatch.setattr(sqlite, '_settings', (None, 0))
    cache = caches.open()
    with FileLock(caches.database.with_suffix('.lock')):
        assert cache.lookup(caches.request('game')).hashes
        # Without other connections, nothing else would prevent the change.
        getattr(cache, '_ROMDiskCache__idle').pop().close()
        assert cache.lookup(caches.request('game')).hashes
        assert caches.sql('PRAGMA journal_mode') == [('delete',)]


def test_threads(caches: Caches) -> None:
    '''Threads that use one cache at once MUST each get correct results, and closing it MUST close all connections.'''
    names = [f'game{index}' for index in range(40)]
    for name in names:
        caches.source(name)
    cache = caches.open()
    barrier = Barrier(8)
    missing: list[tuple[int, str]] = []

    def work(thread: int) -> None:
        digest = HashValue(view='rom', algorithm=f'hash{thread}', value=f'{thread:02x}', size=0x10000)
        barrier.wait()
        cache.store(replace(caches.result(name), hashes=(digest,)) for name in names)
        cache.flush()
        found = cache.lookup_many(map(caches.request, names))
        missing.extend((thread, name) for name, result in zip(names, found, strict=True) if replace(digest, size=0) not in result.hashes)

    threads = [Thread(target=work, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # Another thread may have taken results out of memory, so they may be written shortly after flush() returned.
    found = cache.lookup_many(map(caches.request, names))
    assert [len(result.hashes) for result in found] == [8] * 40, missing
    caches.check_counters()
    cache.close()
    assert getattr(cache, '_ROMDiskCache__idle') == []
    users = FileLock(caches.database.with_suffix('.users'))
    assert users.acquire(blocking=False)
    users.release()
    # The cache opens a new connection if it is used again.
    assert cache.lookup(caches.request('game0')).hashes


def test_query_plans(caches: Caches) -> None:
    '''Lookups MUST use the keys of the tables, without statistics.'''
    caches.fill(['game'], report={})
    assert caches.sql("SELECT count(*) FROM sqlite_master WHERE name LIKE 'sqlite_stat%'") == [(0,)]
    for statement in (
        cache_module._SELECT_RECORD, cache_module._SELECT_RECORD_BY_ID, cache_module._SELECT_HASHES, cache_module._SELECT_METADATA,
        cache_module._SELECT_METADATA_BY_ID,
    ):
        plan = [row[3] for row in caches.sql(f'EXPLAIN QUERY PLAN {statement}', (b'',) * statement.count('?'))]
        assert plan and all(step.startswith('SEARCH') for step in plan), plan


# Several processes


def test_processes_add_hashes(caches: Caches) -> None:
    '''Processes that create the database and add different hashes to one record at once MUST NOT lose any.'''
    directory = caches.database.parent
    directory.mkdir()
    (directory / 'game').touch()
    script = '''
import time
(directory / f'ready-{sys.argv[2]}').touch()
while not (directory / 'go').exists():
    time.sleep(0.001)
cache.store([result('game', digest(f'hash{sys.argv[2]}'))])
cache.flush()
assert cache.lookup(request('game')).hashes
cache.close()
'''
    processes = [
        subprocess.Popen([sys.executable, '-c', SCRIPT_HEADER + script, str(directory), str(index)], stderr=subprocess.PIPE, text=True)
        for index in range(4)
    ]
    pause = Event()
    while any(process.poll() is None for process in processes) and len(tuple(directory.glob('ready-*'))) < 4:
        pause.wait(0.01)
    (directory / 'go').touch()
    assert [process.communicate(timeout=25)[1] for process in processes] == [''] * 4
    assert caches.sql('SELECT algorithm FROM hash ORDER BY algorithm') == [(f'hash{index}',) for index in range(4)]
    caches.check_counters()


def test_process_stopped_during_write(caches: Caches) -> None:
    '''A process that is stopped during a write MUST leave the database as it was, and MUST NOT keep others from writing.'''
    directory = caches.database.parent
    directory.mkdir()
    for name in ('first', 'second'):
        (directory / name).touch()
    process = run(directory, '''
import os
from frit.core.rom import cache as module
cache.store([result('first', digest('crc32'))])
cache.flush()
module._Transaction.finish = lambda self: os._exit(3)
cache.store([result('second', digest('crc32'))])
cache.flush()
''')
    assert process.returncode == 3, process.stderr
    assert caches.names() == {'first'}
    caches.fill(['third'], used=True)
    caches.check_counters()


def test_fork_hooks(caches: Caches, short_timeout: None) -> None:
    '''The parent MUST be able to go on after a fork, and the child MUST start without connections, results, or locks.'''
    cache, unused = caches.open(), caches.open()
    caches.store(cache, caches.result('game'))
    cache_module._before_fork()
    cache_module._after_fork_in_parent()
    assert getattr(cache, '_ROMDiskCache__idle') == []
    assert cache.lookup(caches.request('game')).hashes

    cache.store([caches.result('pending')])
    users = FileLock(caches.database.with_suffix('.users'))
    assert not users.acquire(blocking=False)
    cache_module._before_fork()
    cache_module._after_fork_in_child()
    cache.flush()
    # Nothing else has the file of the lock open here, so closing it has released the lock.
    assert users.acquire(blocking=False)
    users.release()
    assert cache.lookup(caches.request('game')).hashes
    assert caches.names() == {'game'}

    def content_key(selection: Selection) -> bytes:
        with getattr(cache, '_ROMDiskCache__write_lock')():
            cache_module._before_fork()
            cache_module._after_fork_in_child()
        # The connection that was in use now belongs to the parent only.
        setattr(cache, '_ROMDiskCache__active', 1)
        return key('content', 'game')

    cache.lookup(replace(caches.request('game'), content_key=content_key))
    assert cache.lookup(caches.request('game')) == LookupResult()
    assert unused.lookup(caches.request('game')).hashes


@pytest.mark.skipif(not hasattr(os, 'fork'), reason='requires os.fork()')
def test_fork(caches: Caches) -> None:
    '''A child MUST open its own connection, leave the locks of its parent in place, and not store the results of its parent.'''
    directory = caches.database.parent
    directory.mkdir()
    for name in ('parent', 'pending', 'child'):
        (directory / name).touch()
    process = run(directory, '''
import os
from frit.core.filelock import FileLock
unused = ROMDiskCache(directory / 'unused', max_size=1, min_hash_size=1, compression='auto', check_environment=None)
cache.store([result('parent', digest('crc32'))])
cache.flush()
cache.store([result('pending', digest('crc32'))])
child = os.fork()
if child == 0:
    status = 1
    try:
        assert not FileLock(directory / 'cache-v1.users').acquire(blocking=False)
        cache.flush()
        assert cache.lookup(request('parent')).hashes
        assert not cache.lookup(request('pending')).hashes
        cache.store([result('child', digest('crc32'))])
        cache.close()
        # Only the parent holds the lock now.
        assert not FileLock(directory / 'cache-v1.users').acquire(blocking=False)
        status = 0
    finally:
        os._exit(status)
assert os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 0
cache.flush()
assert all(cache.lookup(request(name)).hashes for name in ('parent', 'pending', 'child'))
cache.close()
assert FileLock(directory / 'cache-v1.users').acquire(blocking=False)
''')
    assert process.returncode == 0, process.stderr


@pytest.mark.skipif(not hasattr(os, 'fork'), reason='requires os.fork()')
def test_fork_while_in_use(caches: Caches) -> None:
    '''A child MUST NOT use the cache if another thread was writing during the fork, and MUST leave the lock in place.'''
    directory = caches.database.parent
    directory.mkdir()
    (directory / 'game').touch()
    process = run(directory, '''
import os, threading, warnings
from frit.core.filelock import FileLock
from frit.core.rom import cache as module
warnings.simplefilter('ignore', DeprecationWarning)
module._LOCK_TIMEOUT = 0.05
cache.store([result('game', digest('crc32'))])
cache.flush()
started, finish = threading.Event(), threading.Event()
def store(self, prepared):
    started.set()
    finish.wait(20)
module._Transaction.store = store
cache.store([result('game', digest('sha1'))])
thread = threading.Thread(target=cache.flush)
thread.start()
started.wait(20)
child = os.fork()
if child == 0:
    status = 1
    try:
        assert cache.lookup(request('game')) == LookupResult()
        assert not FileLock(directory / 'cache-v1.lock').acquire(blocking=False)
        status = 0
    finally:
        os._exit(status)
assert os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 0
assert not FileLock(directory / 'cache-v1.lock').acquire(blocking=False)
finish.set()
thread.join()
assert cache.lookup(request('game')).hashes
''')
    assert process.returncode == 0, process.stderr
