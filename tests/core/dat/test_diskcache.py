# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.diskcache, using the test database format from conftest.py.'''

import json
import os

from typing import TYPE_CHECKING, Final, cast
lazy import shutil
lazy import time

lazy from threading import Thread
lazy from zipfile import ZipFile

import pytest

lazy import frit.core.filelock as filelock_module

lazy from frit.core.dat import diskcache
lazy from frit.core.dat.base import SourceChanged
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.diskcache import DIR_LOCK_SUFFIX, INDEX_FILE, CacheStats, DiskCache, PruneResult, source_file
lazy from frit.core.dat.formats import _bizhawk
lazy from frit.core.dat.formats.bizhawk_gamedb import BizHawkGameDB
lazy from frit.core.dat.formats.frit_cache import HEADER, INDEX, DATCache
lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.core.util import replace_file

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager
    from pathlib import Path
    from typing import Any

    from frit.core.dat.base import FileDatabase
    from frit.core.util import PathFingerprint

    from ...conftest import FakeMsvcrt


def _write(path: Path, name: str, *entries: str) -> Path:
    lines = ['FRITTESTDB', f'name={name}']

    for entry in entries:
        lines += [f'entry|{entry}|||', f'item|{entry}.bin|1|crc32=00000000|||']

    path.write_text('\n'.join(lines) + '\n')
    return path


def _index(directory: Path) -> list[dict[str, object]]:
    return cast('list[dict[str, object]]', json.loads((directory / INDEX_FILE).read_text())['entries'])


def _pending(directory: Path) -> list[str]:
    return cast('list[str]', json.loads((directory / INDEX_FILE).read_text()).get('pending', []))


def _age(path: Path, seconds: float) -> None:
    '''Move the modification time of a file `seconds` into the future.'''
    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + seconds))


def test_source_file(tmp_path: Path) -> None:
    '''Database paths MUST resolve to the file on the filesystem holding them.'''
    file = tmp_path / 'a.zip'
    file.write_bytes(b'')

    assert source_file(file) == file
    assert source_file(file / 'member.dat') == file
    assert source_file(file / 'dir' / 'member.dat') == file
    assert source_file(tmp_path) is None
    assert source_file(tmp_path / 'missing.dat') is None
    assert source_file(tmp_path / 'missing' / 'missing.dat') is None


def test_load_and_reuse(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Loading MUST cache a database on a miss, and use the cache on a later hit while the file is unchanged.'''
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game 1', 'Game 2')
    cache = DiskCache(tmp_path / 'cache')

    first = cache.load(dat, test_format)
    assert isinstance(first, test_format)

    entries = _index(tmp_path / 'cache')
    assert [(e['path'], e['format']) for e in entries] == [(str(dat.absolute()), 'frit-test-db')]
    assert entries[0]['modified'] == entries[0]['read']

    second = cache.load(dat, test_format, mem_entries=3)
    assert isinstance(second, DATCache)
    assert second.mem_entries == 3
    assert tuple(second) == tuple(first)
    assert second.name == 'A'
    assert second.source == {'path': str(dat.absolute()), 'format': 'frit-test-db'}

    before = _index(tmp_path / 'cache')[0]['read']
    cache.flush()
    assert cast('float', _index(tmp_path / 'cache')[0]['read']) >= cast('float', before)
    cache.flush()

    assert cache.stat() == CacheStats(entries=1, size=cache.stat().size)
    assert cache.stat().size > 0
    assert cache.directory == tmp_path / 'cache'
    assert cache.max_entries == 1000


def test_outdated_entry(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''An entry older than its file MUST be removed and treated as a miss.'''
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache = DiskCache(tmp_path / 'cache')
    cache.load(dat, test_format)
    old_dir = _index(tmp_path / 'cache')[0]['dir']

    _write(dat, 'A', 'Changed')
    _age(dat, 60)

    assert cache.lookup(dat, 'frit-test-db') is None
    assert _index(tmp_path / 'cache') == []
    assert not (tmp_path / 'cache' / cast('str', old_dir)).exists()

    reloaded = cache.load(dat, test_format)
    assert [entry.name for entry in reloaded] == ['Changed']
    assert len(_index(tmp_path / 'cache')) == 1


def test_outdated_disk_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A source cache made before disks were excluded from unsized MUST be rebuilt.'''
    path = tmp_path / 'disk.xml'
    path.write_text(
        '<datafile><header><name>Disks</name></header><game name="game">'
        f'<disk name="disk" sha1="{"1" * 40}"/></game></datafile>',
    )
    directory = tmp_path / 'cache'
    cache = DiskCache(directory)
    with monkeypatch.context() as old:
        old.setattr(diskcache, '_FORMAT_REVISIONS', frozendict())
        cache.store(LogiqxDAT(path))

    assert cache.lookup(path, 'logiqx-xml') is None
    assert isinstance(cache.load(path, LogiqxDAT), LogiqxDAT)
    reloaded = cache.load(path, LogiqxDAT)
    assert isinstance(reloaded, DATCache)
    with reloaded._open_index() as index:
        assert not index.unsized


@pytest.mark.parametrize('missing', ('header.json', 'index.sqlite'))
def test_entry_without_header_or_index(test_format: type[FileDatabase], tmp_path: Path, missing: str) -> None:
    '''An entry whose cache has no header or match index, such as one written in an older layout, MUST be removed and treated as a miss.'''
    assert missing in (HEADER, INDEX)
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache = DiskCache(tmp_path / 'cache')
    header = cache.store(test_format(dat))
    (header.parent / missing).unlink()

    assert cache.lookup(dat, 'frit-test-db') is None
    assert _index(tmp_path / 'cache') == []
    assert not header.parent.exists()
    assert [entry.name for entry in cache.load(dat, test_format)] == ['Game']


@pytest.mark.parametrize('seconds', (60, -60, -2))
def test_outdated_by_any_mtime_change(test_format: type[FileDatabase], tmp_path: Path, seconds: float) -> None:
    '''Any change to the reported modification time MUST outdate an entry, including times earlier than it was written.

       Timestamps set by the filesystem can lag the clock, so a file changed after its entry was written can report an
       earlier time.'''
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache = DiskCache(tmp_path / 'cache')
    cache.load(dat, test_format)
    assert _index(tmp_path / 'cache')[0]['source_mtime'] == dat.stat().st_mtime_ns
    assert cache.is_cached(dat, 'frit-test-db') is True

    st = dat.stat()
    os.utime(dat, ns=(st.st_atime_ns, st.st_mtime_ns + int(seconds * 1e9)))

    assert cache.is_cached(dat, 'frit-test-db') is False
    assert cache.lookup(dat, 'frit-test-db') is None
    assert _index(tmp_path / 'cache') == []


def test_unchanged_mtime_not_detected(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''A rewrite that leaves the modification time as it was is not detected, as documented.'''
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache = DiskCache(tmp_path / 'cache')
    cache.load(dat, test_format)
    st = dat.stat()

    _write(dat, 'A', 'Changed')
    os.utime(dat, ns=(st.st_atime_ns, st.st_mtime_ns))

    loaded = cache.load(dat, test_format)
    assert isinstance(loaded, DATCache)
    assert [entry.name for entry in loaded] == ['Game']


def test_entry_without_source_mtime(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Entries written without the modification time of their file MUST be treated as outdated, deleting their directories.'''
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache = DiskCache(tmp_path / 'cache')
    cache.load(dat, test_format)
    index_path = tmp_path / 'cache' / INDEX_FILE
    data = json.loads(index_path.read_text())
    del data['entries'][0]['source_mtime']
    index_path.write_text(json.dumps(data))
    directory = tmp_path / 'cache' / data['entries'][0]['dir']

    assert cache.is_cached(dat, 'frit-test-db') is False
    assert cache.lookup(dat, 'frit-test-db') is None
    assert _index(tmp_path / 'cache') == []
    assert not directory.exists()


def _gamedb(directory: Path) -> Path:
    '''Write a BizHawk game database including `gamedb_a.txt` and the missing `gamedb_user.txt` to `directory`.'''
    directory.mkdir()
    (directory / 'gamedb_a.txt').write_text(f'{"0" * 40}\t\tIncluded\tSYS\n')
    dat = directory / 'gamedb.txt'
    dat.write_text('#include gamedb_a.txt\n#includeuser gamedb_user.txt\n')
    return dat


def test_dependencies(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''The state of the files a database depends on MUST be recorded, and only for databases that have such files.'''
    dat = _gamedb(tmp_path / 'db')
    single = _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache = DiskCache(tmp_path / 'cache')
    cache.load(dat, BizHawkGameDB)
    cache.load(single, test_format)
    dependencies = cast('list[dict[str, object]]', _index(tmp_path / 'cache')[0]['dependencies'])
    included, user = dat.parent / 'gamedb_a.txt', dat.parent / 'gamedb_user.txt'
    st, parent = included.stat(), dat.parent.stat()

    assert dependencies == [
        {'path': str(included), 'state': [str(included), st.st_mode, st.st_size, st.st_mtime_ns]},
        {'path': str(user), 'state': [str(dat.parent), parent.st_mode, parent.st_size, parent.st_mtime_ns]},
    ]
    assert 'dependencies' not in _index(tmp_path / 'cache')[1]
    assert cache.is_cached(dat, 'bizhawk-gamedb') is True
    assert cache.is_cached(single, 'frit-test-db') is True


def test_dependency_without_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A dependency with no existing path among it and its ancestors MUST be recorded without a state.'''
    dat = _gamedb(tmp_path / 'db')
    fingerprint = diskcache.path_fingerprint

    # The file the database is loaded from keeps its fingerprint, which is checked before an entry is written.
    def dependency_fingerprint(path: Path) -> PathFingerprint:
        return fingerprint(path) if path == dat else None

    monkeypatch.setattr(diskcache, 'path_fingerprint', dependency_fingerprint)
    monkeypatch.setattr(_bizhawk, 'path_fingerprint', dependency_fingerprint)
    cache = DiskCache(tmp_path / 'cache')
    cache.load(dat, BizHawkGameDB)

    assert [d['state'] for d in cast('list[dict[str, object]]', _index(tmp_path / 'cache')[0]['dependencies'])] == [None, None]
    assert cache.is_cached(dat, 'bizhawk-gamedb') is True


def test_changed_dependency(tmp_path: Path) -> None:
    '''A change to a file a database depends on MUST outdate its entry.'''
    dat = _gamedb(tmp_path / 'db')
    cache = DiskCache(tmp_path / 'cache')
    assert [entry.name for entry in cache.load(dat, BizHawkGameDB)] == ['Included']

    (dat.parent / 'gamedb_a.txt').write_text(f'{"0" * 40}\t\tChanged\tSYS\n')
    _age(dat.parent / 'gamedb_a.txt', 60)

    assert cache.is_cached(dat, 'bizhawk-gamedb') is False
    assert cache.lookup(dat, 'bizhawk-gamedb') is None
    assert _index(tmp_path / 'cache') == []
    assert [entry.name for entry in cache.load(dat, BizHawkGameDB)] == ['Changed']


def test_created_dependency(tmp_path: Path) -> None:
    '''Creating a file a database looked for but did not find MUST outdate its entry.'''
    dat = _gamedb(tmp_path / 'db')
    cache = DiskCache(tmp_path / 'cache')
    cache.load(dat, BizHawkGameDB)
    assert cache.is_cached(dat, 'bizhawk-gamedb') is True

    (dat.parent / 'gamedb_user.txt').write_text(f'{"1" * 40}\t\tUser\tSYS\n')

    assert cache.is_cached(dat, 'bizhawk-gamedb') is False
    assert [entry.name for entry in cache.load(dat, BizHawkGameDB)] == ['Included', 'User']


#: The root directory, and a path in it, which are absolute on every platform, unlike '/' on Windows.
_ROOT: Final = os.path.abspath(os.sep)
_ROOT_A: Final = os.path.join(_ROOT, 'a')


@pytest.mark.parametrize('value, entries', (
    ('x', 0),
    (['x'], 0),
    ([{'path': 'relative', 'state': None}], 0),
    ([{'path': _ROOT_A}], 0),
    ([{'path': _ROOT_A, 'state': [_ROOT_A, 1, 2]}], 0),
    ([{'path': _ROOT_A, 'state': ['relative', 1, 2, 3]}], 0),
    ([{'path': _ROOT_A, 'state': [_ROOT_A, 1, 2, 3.5]}], 0),
    ([{'path': _ROOT_A, 'state': [_ROOT_A, 1, True, 3]}], 0),
    ([{'path': _ROOT_A, 'state': _ROOT_A}], 0),
    ([], 1),
    ([{'path': _ROOT_A, 'state': None}], 1),
    ([{'path': _ROOT_A, 'state': [_ROOT, 1, 2, 3]}], 1),
))
def test_invalid_dependencies(tmp_path: Path, value: object, entries: int) -> None:
    '''Entries whose recorded dependencies are malformed or name relative paths MUST be ignored.'''
    cache_dir = tmp_path / 'cache'
    cache_dir.mkdir()
    entry = {
        'path': str(tmp_path / 'a.txt'), 'format': 'bizhawk-gamedb', 'dir': 'a' * 32, 'modified': 0, 'read': 0, 'source_mtime': 1,
        'dependencies': value,
    }
    (cache_dir / INDEX_FILE).write_text(json.dumps({'version': 0, 'entries': [entry]}))

    assert DiskCache(cache_dir).stat().entries == entries


@pytest.mark.parametrize('value, entries', ((1.5, 0), (True, 0), ('1', 0), (None, 0), (1, 1)))
def test_invalid_source_mtime(test_format: type[FileDatabase], tmp_path: Path, value: object, entries: int) -> None:
    '''Entries whose recorded modification time is not an integer MUST be ignored.'''
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache_dir = tmp_path / 'cache'
    cache_dir.mkdir()
    entry = {'path': str(dat), 'format': 'frit-test-db', 'dir': 'a' * 32, 'modified': 0, 'read': 0, 'source_mtime': value}
    (cache_dir / INDEX_FILE).write_text(json.dumps({'version': 0, 'entries': [entry]}))

    assert DiskCache(cache_dir).stat().entries == entries


def test_formats_cached_separately(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Entries MUST be specific to the format a database was loaded as, and caches themselves MUST NOT be cached.'''
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache = DiskCache(tmp_path / 'cache')
    cache.load(dat, test_format)

    assert cache.lookup(dat, 'other-format') is None
    assert cache.lookup(dat, 'frit-test-db') is not None

    header = tmp_path / 'cache' / cast('str', _index(tmp_path / 'cache')[0]['dir']) / HEADER
    assert isinstance(cache.load(header, DATCache), DATCache)
    assert len(_index(tmp_path / 'cache')) == 1


def test_archive_members(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Databases in archives MUST be cached by their member path, and be outdated by changes to the archive.'''
    archive = tmp_path / 'pack.zip'

    with ZipFile(archive, 'w') as output:
        output.writestr('d.testdb', 'FRITTESTDB\nname=D\nentry|Game|||\n')

    cache = DiskCache(tmp_path / 'cache')
    member = archive / 'd.testdb'
    cache.load(member, test_format)

    assert [e['path'] for e in _index(tmp_path / 'cache')] == [str(member.absolute())]
    assert isinstance(cache.load(member, test_format), DATCache)

    _age(archive, 60)
    assert cache.lookup(member, 'frit-test-db') is None


def test_not_on_filesystem(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Databases that are not on the filesystem MUST be loaded directly and never cached.'''
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    database = test_format(dat)
    cache = DiskCache(tmp_path / 'cache')

    monkeypatch.setattr('frit.core.dat.diskcache.source_file', lambda path: None)

    assert cache.lookup(dat, 'frit-test-db') is None
    assert isinstance(cache.load(dat, test_format), test_format)

    with pytest.raises(ValueError, match='not on the filesystem'):
        cache.store(database)

    assert not (tmp_path / 'cache' / INDEX_FILE).exists()


def test_load_failures(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''Failures to use or write the cache MUST be logged and fall back to loading the database directly.'''
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache = DiskCache(tmp_path / 'cache')
    cache.load(dat, test_format)
    header = tmp_path / 'cache' / cast('str', _index(tmp_path / 'cache')[0]['dir']) / HEADER
    header.write_text('{"format":"frit-dat-cache-v0"}')

    assert isinstance(cache.load(dat, test_format), test_format)
    assert 'Could not load the cached copy' in caplog.text

    def broken(*args: object, **kwargs: object) -> None:
        raise OSError('boom')

    monkeypatch.setattr(DiskCache, '_DiskCache__lookup_many', broken)
    monkeypatch.setattr(DiskCache, 'store', broken)
    assert isinstance(cache.load(dat, test_format), test_format)
    assert 'Could not read the DAT cache' in caplog.text
    assert 'Could not cache' in caplog.text


def test_store_failure_cleans_up(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A cache that fails to be written MUST NOT be left behind.'''
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache = DiskCache(tmp_path / 'cache')

    def broken(*args: object, **kwargs: object) -> None:
        (tmp_path / 'cache' / 'partial').mkdir(parents=True)
        raise ValueError('cannot cache')

    monkeypatch.setattr('frit.core.dat.diskcache.write_cache', broken)
    monkeypatch.setattr('frit.core.dat.diskcache.uuid.uuid4', lambda: type('U', (), {'hex': 'partial'})())

    with pytest.raises(ValueError, match='cannot cache'):
        cache.store(test_format(dat))

    assert not (tmp_path / 'cache' / 'partial').exists()


def test_zero_limit(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''A cache limited to no entries MUST NOT store anything, and negative limits MUST be rejected.'''
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache = DiskCache(tmp_path / 'cache', max_entries=0)

    with pytest.raises(ValueError, match='limited to 0'):
        cache.store(test_format(dat))

    assert isinstance(cache.load(dat, test_format), test_format)

    with pytest.raises(ValueError, match='must not be negative'):
        DiskCache(tmp_path / 'cache', max_entries=-1)


def test_prune(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Pruning MUST remove entries for missing files, then incomplete entries, then the least recently used entries over the limit.'''
    dats = [_write(tmp_path / f'{n}.testdb', str(n), 'Game') for n in range(6)]
    cache = DiskCache(tmp_path / 'cache', max_entries=10)

    for dat in dats:
        cache.store(test_format(dat))

    entries = _index(tmp_path / 'cache')
    dirs = {cast('str', e['path']): tmp_path / 'cache' / cast('str', e['dir']) for e in entries}

    # Make the read times distinct and in a known order: 5 is the oldest, then 4, then 3.
    for n, entry in enumerate(entries):
        entry['read'] = 1000.0 - n

    (tmp_path / 'cache' / INDEX_FILE).write_text(json.dumps({'version': 0, 'entries': entries}))

    dats[0].unlink()
    (dirs[str(dats[1].absolute())] / HEADER).unlink()
    (dirs[str(dats[2].absolute())] / INDEX).unlink()
    size = cache.stat().size

    result = cache.prune()
    assert result.removed == 3
    assert result.freed > 0
    # The index also shrinks, so the cache shrinks by at least the size of the removed cache directories.
    assert cache.stat().entries == 3
    assert cache.stat().size <= size - result.freed

    limited = DiskCache(tmp_path / 'cache', max_entries=2)
    assert limited.prune().removed == 1
    assert [e['path'] for e in _index(tmp_path / 'cache')] == [str(dats[3].absolute()), str(dats[4].absolute())]

    result = limited.prune(required=1)
    assert result.removed == 1 and result.freed > 0
    assert limited.prune() == PruneResult(removed=0, freed=0)
    assert [e['path'] for e in _index(tmp_path / 'cache')] == [str(dats[3].absolute())]


def test_store_frees_space(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Storing MUST replace any existing entry for the database, and free space for itself first.'''
    dats = [_write(tmp_path / f'{n}.testdb', str(n), 'Game') for n in range(3)]
    cache = DiskCache(tmp_path / 'cache', max_entries=2)

    for dat in dats:
        cache.store(test_format(dat))

    cache.store(test_format(dats[2]))
    assert [e['path'] for e in _index(tmp_path / 'cache')] == [str(dats[1].absolute()), str(dats[2].absolute())]
    assert len([p for p in (tmp_path / 'cache').iterdir() if p.is_dir()]) == 2


def test_put_without_verify(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Storing without `verify` MUST keep broken and missing entries, and only evict the least recently used entries.'''
    dats = [_write(tmp_path / f'{n}.testdb', str(n), 'Game') for n in range(4)]
    cache = DiskCache(tmp_path / 'cache', max_entries=3)

    for dat in dats[:3]:
        cache.store(test_format(dat))

    dirs = {cast('str', e['path']): tmp_path / 'cache' / cast('str', e['dir']) for e in _index(tmp_path / 'cache')}
    dats[1].unlink()
    (dirs[str(dats[2].absolute())] / HEADER).unlink()
    result = cache.put(test_format(dats[3]), verify=False)
    assert result.prune == PruneResult(removed=1, freed=result.prune.freed, evicted=1)
    assert [e['path'] for e in _index(tmp_path / 'cache')] == [str(p.absolute()) for p in dats[1:]]

    verified = cache.put(test_format(dats[3]))
    assert (verified.prune.missing, verified.prune.broken, verified.prune.evicted) == (1, 1, 0)
    assert [e['path'] for e in _index(tmp_path / 'cache')] == [str(dats[3].absolute())]


@pytest.mark.parametrize('content', ('not json', '[]', '{"version":1,"entries":[]}', '{"version":0,"entries":[{"path":1}]}',
                                     '{"version":0,"entries":[1]}'))
def test_invalid_index(test_format: type[FileDatabase], tmp_path: Path, content: str, caplog: pytest.LogCaptureFixture) -> None:
    '''Invalid indexes and index entries MUST be ignored.'''
    (tmp_path / 'cache').mkdir()
    (tmp_path / 'cache' / INDEX_FILE).write_text(content)

    assert DiskCache(tmp_path / 'cache').stat().entries == 0


def test_stat_empty(tmp_path: Path) -> None:
    '''A cache that has not been written to MUST be reported as empty, and MUST NOT be created by stat() or prune().'''
    assert DiskCache(tmp_path / 'cache').stat() == CacheStats(entries=0, size=0)
    assert DiskCache(tmp_path / 'cache').prune() == PruneResult(removed=0, freed=0)
    assert not (tmp_path / 'cache').exists()


def test_scan_with_disk_cache(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Scanning with a disk cache MUST load databases through it, and record their use.'''
    root = tmp_path / 'dats'
    root.mkdir()
    _write(root / 'a.testdb', 'A', 'Game')
    _write(root / 'b.testdb', 'B', 'Game')
    cache = DiskCache(tmp_path / 'cache')

    first = DatabaseCollection.scan(root, disk_cache=cache, mem_entries=1)
    second = DatabaseCollection.scan(root, disk_cache=cache, mem_entries=1)

    assert [type(d) for d in first] == [test_format, test_format]
    assert [type(d) for d in second] == [DATCache, DATCache]
    assert [d.name for d in second] == ['A', 'B']
    assert all(cast('DATCache', d).mem_entries == 1 for d in second)
    assert cache.stat().entries == 2


def test_scan_flush_failure(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                            caplog: pytest.LogCaptureFixture) -> None:
    '''Failures to record the use of cached databases MUST be logged and otherwise ignored.'''
    _write(tmp_path / 'a.testdb', 'A', 'Game')
    cache = DiskCache(tmp_path / 'cache')

    def broken(self: DiskCache) -> None:
        raise OSError('boom')

    monkeypatch.setattr(DiskCache, 'flush', broken)

    assert len(DatabaseCollection.scan(tmp_path / 'a.testdb', disk_cache=cache)) == 1
    assert 'Could not update the DAT cache' in caplog.text


def test_incomplete_header(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Entries whose headers are unreadable MUST be pruned as incomplete.'''
    cache = DiskCache(tmp_path / 'cache')
    cache.store(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game')))
    (tmp_path / 'cache' / cast('str', _index(tmp_path / 'cache')[0]['dir']) / HEADER).write_text('{}')

    assert cache.prune().removed == 1


def test_size_ignores_vanished_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files removed while the size of the cache is measured MUST be ignored.'''
    (tmp_path / 'cache').mkdir()
    (tmp_path / 'cache' / 'gone').write_bytes(b'x')
    lstat = os.lstat

    def vanishing(path: str, *args: object, **kwargs: object) -> os.stat_result:
        if str(path).endswith('gone'):
            raise FileNotFoundError(path)
        return lstat(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, 'lstat', vanishing)
        stats = DiskCache(tmp_path / 'cache').stat()

    assert stats.entries == 0
    assert stats.size == 0


def test_windows_locking(test_format: type[FileDatabase], tmp_path: Path, fake_windows: FakeMsvcrt) -> None:
    '''The cache MUST lock its index and keep directories being read with the byte-range locks of Windows.'''
    import gc

    cache = DiskCache(tmp_path / 'cache', max_entries=1)
    dat_a = _write(tmp_path / 'a.testdb', 'A', 'Game A')
    cache.store(test_format(dat_a))
    reader = cache.load(dat_a, test_format)
    assert isinstance(reader, DATCache)
    entry_dir = reader.path.parent

    cache.store(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B')))
    assert entry_dir.exists()
    assert _pending(tmp_path / 'cache') == [entry_dir.name]
    assert [e.name for e in reader] == ['Game A']

    del reader
    gc.collect()
    assert cache.stat().entries == 1
    assert not entry_dir.exists()
    assert _pending(tmp_path / 'cache') == []
    # Every lock taken was released.
    assert all(not ranges for ranges in fake_windows.ranges.values())


def test_flush_skips_stale_reads(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Recorded times of use MUST NOT move times of use backwards, or apply to entries that were replaced.'''
    dats = [_write(tmp_path / f'{n}.testdb', str(n), 'Game') for n in range(2)]
    cache = DiskCache(tmp_path / 'cache')

    for dat in dats:
        cache.store(test_format(dat))

    assert cache.lookup(dats[0], 'frit-test-db') is not None
    assert cache.lookup(dats[1], 'frit-test-db') is not None

    entries = _index(tmp_path / 'cache')
    entries[0]['read'] = 1e12
    entries[1]['dir'] = 'replaced'
    (tmp_path / 'cache' / INDEX_FILE).write_text(json.dumps({'version': 0, 'entries': entries}))
    cache.flush()

    assert [e['read'] for e in _index(tmp_path / 'cache')] == [1e12, entries[1]['read']]


def test_is_cached_and_put(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''is_cached() and put() MUST report freshness, updates, and prune breakdown accurately.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=2)
    dat_a = _write(tmp_path / 'a.testdb', 'A', 'Game A')
    dat_b = _write(tmp_path / 'b.testdb', 'B', 'Game B')
    dat_c = _write(tmp_path / 'c.testdb', 'C', 'Game C')

    assert cache.is_cached(dat_a, 'frit-test-db') is False
    assert not cache_dir.exists()
    assert cache.is_cached(tmp_path / 'nonexistent.testdb', 'frit-test-db') is False

    res_a = cache.put(test_format(dat_a))
    assert res_a.updated is False
    assert res_a.prune == PruneResult(removed=0, freed=0, missing=0, broken=0, evicted=0)
    assert cache.is_cached(dat_a, 'frit-test-db') is True
    assert cache.is_cached(dat_b, 'frit-test-db') is False

    res_a_upd = cache.put(test_format(dat_a))
    assert res_a_upd.updated is True
    assert res_a_upd.prune.evicted == 0

    os.utime(dat_a, (time.time() + 10, time.time() + 10))
    assert cache.is_cached(dat_a, 'frit-test-db') is False

    cache.put(test_format(dat_b))
    res_c = cache.put(test_format(dat_c))
    assert res_c.updated is False
    assert res_c.prune.evicted == 1
    assert res_c.prune.broken == 0
    assert res_c.prune.missing == 0


@pytest.mark.usefixtures('posix_locks')
def test_concurrent_lookup_flush_and_put(
    test_format: type[FileDatabase],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    posix_locks: None,
) -> None:
    '''Concurrent lookup(), flush(), and put() MUST stay consistent even without POSIX flock.'''
    from threading import Barrier, Thread

    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=8)
    dats = [_write(tmp_path / f'd{i}.testdb', f'G{i}', f'Game {i}') for i in range(4)]

    for dat in dats:
        cache.put(test_format(dat))

    # Exercise intra-process thread locking without relying on the platform's file locks.
    monkeypatch.setattr(filelock_module, '_windows', lambda: False)

    barrier = Barrier(4)
    errors: list[BaseException] = []

    def lookup_and_flush(index: int) -> None:
        barrier.wait()
        try:
            for _ in range(15):
                assert cache.lookup(dats[index % len(dats)], 'frit-test-db') is not None
                cache.flush()
        except BaseException as exc:
            errors.append(exc)

    def writer() -> None:
        barrier.wait()
        try:
            extra = _write(tmp_path / 'extra.testdb', 'E', 'Extra')
            for _ in range(5):
                cache.put(test_format(extra))
        except BaseException as exc:
            errors.append(exc)

    threads = [
        Thread(target=lookup_and_flush, args=(0,)),
        Thread(target=lookup_and_flush, args=(1,)),
        Thread(target=lookup_and_flush, args=(2,)),
        Thread(target=writer),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(_index(cache_dir)) == 5


def test_eviction_deferred_while_datcache_reader_alive(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Evicting a cache entry MUST NOT delete its directory while DATCache readers loaded from it are still alive.'''
    import gc

    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    dat_a = _write(tmp_path / 'a.testdb', 'A', 'Game A1', 'Game A2')
    dat_b = _write(tmp_path / 'b.testdb', 'B', 'Game B1')

    cache.put(test_format(dat_a))
    reader1 = cache.load(dat_a, test_format)
    reader2 = cache.load(dat_a, test_format)
    assert isinstance(reader1, DATCache)
    assert isinstance(reader2, DATCache)
    entry_dir = reader1.path.parent

    # Evict dat_a by storing dat_b (max_entries=1).
    cache.put(test_format(dat_b))
    assert entry_dir.exists()

    # Lazy chunk reads on both readers must still succeed after eviction.
    assert [e.name for e in reader1] == ['Game A1', 'Game A2']
    del reader1
    gc.collect()
    assert entry_dir.exists()

    assert [e.name for e in reader2] == ['Game A1', 'Game A2']
    assert _pending(cache_dir) == [entry_dir.name]
    del reader2
    gc.collect()

    # The directory is deleted by the next use of the cache once no reader holds it.
    assert entry_dir.exists()
    cache.stat()
    assert not entry_dir.exists()
    assert not entry_dir.with_name(f'{entry_dir.name}{DIR_LOCK_SUFFIX}').exists()
    assert _pending(cache_dir) == []


def _lease_files(cache_dir: Path) -> list[str]:
    directory = cache_dir / 'readers'
    return sorted(p.name for p in directory.iterdir()) if directory.exists() else []


def _leased_dirs(cache_dir: Path) -> list[list[str]]:
    return [json.loads((cache_dir / 'readers' / name).read_text())['dirs'] for name in _lease_files(cache_dir) if name.endswith('.json')]


def test_readers_share_lease(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Databases opened from a cache MUST be recorded in one lease of the process, kept until the last of them is gone.'''
    import gc

    from frit.core.filelock import FileLock

    acquired: list[Path] = []

    class CountingLock(FileLock):
        __slots__ = ()

        def acquire(self: CountingLock, *, blocking: bool = True, timeout: float | None = None) -> bool:
            acquired.append(self.path)
            return super().acquire(blocking=blocking, timeout=timeout)

    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=2)
    dats = [_write(tmp_path / f'{n}.testdb', str(n), f'Game {n}') for n in range(4)]

    for dat in dats[:2]:
        cache.put(test_format(dat))

    monkeypatch.setattr(diskcache, 'FileLock', CountingLock)
    readers = [cache.load(dats[0], test_format), *cache.load_cached(((dats[0], test_format), (dats[1], test_format))).values()]
    assert all(isinstance(reader, DATCache) for reader in readers)
    first, _, second = (reader.path.parent.name for reader in readers)
    lease = [name for name in _lease_files(cache_dir) if name.endswith('.lock')]
    assert len(lease) == 1
    assert _lease_files(cache_dir) == sorted((lease[0], lease[0].replace('.lock', '.json')))
    assert _leased_dirs(cache_dir) == [sorted((first, second))]
    # Only the lease is locked, not the directories being read.
    assert not {cache_dir / f'{name}{DIR_LOCK_SUFFIX}' for name in (first, second)} & set(acquired)
    assert diskcache._Lease.held(cache_dir, first) == 2
    assert diskcache._Lease.held(cache_dir, second) == 1

    # The lease keeps evicted directories from being deleted, including by this process.
    for dat in dats[2:]:
        cache.put(test_format(dat))

    assert (cache_dir / first).exists() and (cache_dir / second).exists()
    assert sorted(_pending(cache_dir)) == sorted((first, second))

    del readers[0]
    gc.collect()
    assert diskcache._Lease.held(cache_dir, first) == 1
    cache.stat()
    assert (cache_dir / first).exists()

    del readers[0]
    gc.collect()
    assert _leased_dirs(cache_dir) == [[second]]
    cache.stat()
    assert not (cache_dir / first).exists()
    assert (cache_dir / second).exists()

    # The lease is deleted with its last reader.
    del readers
    gc.collect()
    assert _lease_files(cache_dir) == []
    cache.stat()
    assert not (cache_dir / second).exists()
    assert _pending(cache_dir) == []

    # A new reader creates a new lease.
    reader = cache.load(dats[2], test_format)
    assert isinstance(reader, DATCache)
    assert _leased_dirs(cache_dir) == [[reader.path.parent.name]]


def test_reader_release_once(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Releasing a reader more than once MUST NOT release the directory for other readers.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir)
    cache.put(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A')))
    name = _index(cache_dir)[0]['dir']
    assert isinstance(name, str)
    first, second = diskcache._Lease.acquire(cache_dir, (name, name))
    first.release()
    first.release()
    assert diskcache._Lease.held(cache_dir, name) == 1
    assert _leased_dirs(cache_dir) == [[name]]
    second.release()
    assert diskcache._Lease.held(cache_dir, name) == 0
    assert _lease_files(cache_dir) == []
    assert diskcache._Lease.acquire(cache_dir, ()) == ()
    # Releasing a reader of a lease that has been deleted does nothing.
    diskcache._SharedReader(cast('diskcache._Lease', getattr(second, '_SharedReader__lease')), name).release()
    assert _lease_files(cache_dir) == []


def test_reader_release_in_finalizer(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Releasing the last reader of a lease MUST NOT deadlock in a thread that holds the lock of the leases of the process.

       Garbage collection can run the finalizer that releases a reader
       while its thread holds that lock, such as in _Lease.held().'''
    cache_dir = tmp_path / 'cache'
    DiskCache(cache_dir).put(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A')))
    name = cast('str', _index(cache_dir)[0]['dir'])
    (reader,) = diskcache._Lease.acquire(cache_dir, (name,))
    lock = cast('AbstractContextManager[object]', getattr(diskcache._Lease, '_Lease__LEASES_LOCK'))

    def finalize() -> None:
        with lock:
            reader.release()

    thread = Thread(target=finalize, daemon=True)
    thread.start()
    thread.join(10)
    assert not thread.is_alive()
    assert diskcache._Lease.held(cache_dir, name) == 0
    assert _lease_files(cache_dir) == []


def test_lease_per_process(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A process MUST NOT use a lease created by its parent before fork().'''
    cache_dir = tmp_path / 'cache'
    DiskCache(cache_dir).put(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A')))
    name = cast('str', _index(cache_dir)[0]['dir'])
    (parent,) = diskcache._Lease.acquire(cache_dir, (name,))
    pid = os.getpid()
    monkeypatch.setattr(os, 'getpid', lambda: pid + 1)
    assert diskcache._Lease.held(cache_dir, name) == 0
    (child,) = diskcache._Lease.acquire(cache_dir, (name,))
    assert len(_leased_dirs(cache_dir)) == 2
    child.release()
    monkeypatch.setattr(os, 'getpid', lambda: pid)
    assert diskcache._Lease.held(cache_dir, name) == 1
    parent.release()
    assert _lease_files(cache_dir) == []


def test_lease_closed_while_acquiring(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A lease deleted by the release of its last reader while it is being added to MUST be replaced by a new one.'''
    cache_dir = tmp_path / 'cache'
    DiskCache(cache_dir).put(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A')))
    name = cast('str', _index(cache_dir)[0]['dir'])
    (old,) = diskcache._Lease.acquire(cache_dir, (name,))
    lease = getattr(old, '_SharedReader__lease')
    leases = cast('dict[object, object]', getattr(diskcache._Lease, '_Lease__LEASES'))
    key = next(k for k, v in leases.items() if v is lease)
    old.release()
    assert key not in leases

    class Stale(dict[object, object]):
        '''Return the deleted lease once, as if it was looked up just before it was deleted.'''
        __slots__ = ('seen',)

        def get(self: Stale, k: object, default: object = None) -> object:
            if k == key and not hasattr(self, 'seen'):
                self.seen = True
                return lease
            return super().get(k, default)

    monkeypatch.setattr(diskcache._Lease, '_Lease__LEASES', Stale())
    (new,) = diskcache._Lease.acquire(cache_dir, (name,))
    assert getattr(new, '_SharedReader__lease') is not lease
    assert _leased_dirs(cache_dir) == [[name]]
    new.release()
    assert _lease_files(cache_dir) == []


def test_lease_deletion_failures(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                 caplog: pytest.LogCaptureFixture) -> None:
    '''Failures to delete leases MUST be logged and otherwise ignored.'''
    import logging

    from pathlib import Path as RealPath

    caplog.set_level(logging.DEBUG, logger='frit.core.dat.diskcache')
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    cache.put(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A')))
    name = cast('str', _index(cache_dir)[0]['dir'])
    (reader,) = diskcache._Lease.acquire(cache_dir, (name,))
    real = RealPath.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.parent.name == 'readers':
            raise PermissionError('denied')
        real(self, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(RealPath, 'unlink', unlink)
        reader.release()
        assert 'Could not delete the DAT cache reader lease' in caplog.text
        assert len(_lease_files(cache_dir)) == 2

        # The lease left behind is stale, as its lock is no longer held.
        cache.put(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B')))
        assert 'Could not delete the stale DAT cache reader lease' in caplog.text
        assert not (cache_dir / name).exists()

    # Stale leases are deleted the next time a directory is.
    cache.stat()
    assert len(_lease_files(cache_dir)) == 2
    cache.put(test_format(_write(tmp_path / 'c.testdb', 'C', 'Game C')))
    assert _lease_files(cache_dir) == []


def test_lease_first_add_failure(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A new lease MUST be deleted if the first directories cannot be added to it.'''
    cache_dir = tmp_path / 'cache'
    DiskCache(cache_dir).put(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A')))
    name = cast('str', _index(cache_dir)[0]['dir'])
    real = cast('Callable[[object], None]', getattr(diskcache._Lease, '_Lease__write'))
    calls: list[None] = []

    def write(self: object) -> None:
        calls.append(None)
        if len(calls) > 1:
            raise OSError('disk full')
        real(self)

    monkeypatch.setattr(diskcache._Lease, '_Lease__write', write)

    with pytest.raises(OSError, match='disk full'):
        diskcache._Lease.acquire(cache_dir, (name,))

    assert diskcache._Lease.held(cache_dir, name) == 0
    assert _lease_files(cache_dir) == []


def test_concurrent_readers(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Databases opened, released, and evicted from several threads at once MUST keep exactly the directories in use.'''
    import gc

    from threading import Barrier, Thread

    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=4)
    dats = [_write(tmp_path / f'{n}.testdb', str(n), f'Game {n}') for n in range(4)]

    for dat in dats:
        cache.put(test_format(dat))

    keeper = cache.load(dats[0], test_format)
    assert isinstance(keeper, DATCache)
    barrier = Barrier(5)
    errors: list[BaseException] = []

    def churn(index: int) -> None:
        barrier.wait()
        try:
            for _ in range(20):
                loaded = cache.load_cached([(dat, test_format) for dat in dats])
                assert [[entry.name for entry in loaded[n]] for n in sorted(loaded)] == [[f'Game {n}'] for n in sorted(loaded)]
                del loaded
        except BaseException as exc:
            errors.append(exc)

    def writer() -> None:
        barrier.wait()
        try:
            for _ in range(10):
                cache.put(test_format(dats[0]))
        except BaseException as exc:
            errors.append(exc)

    threads = [*(Thread(target=churn, args=(n,)) for n in range(4)), Thread(target=writer)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    gc.collect()
    assert errors == []
    assert _leased_dirs(cache_dir) == [[keeper.path.parent.name]]
    assert keeper.path.parent.exists()
    assert [entry.name for entry in keeper] == ['Game 0']
    del keeper
    gc.collect()
    assert _lease_files(cache_dir) == []
    cache.stat()
    assert _pending(cache_dir) == []
    assert sorted(p.name for p in cache_dir.iterdir() if p.is_dir() and p.name != 'readers') == sorted(str(e['dir']) for e in _index(cache_dir))


def test_stale_leases_deleted(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Leases whose lock is not held MUST NOT keep directories, and MUST be deleted by the next deletion.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    dat_a = _write(tmp_path / 'a.testdb', 'A', 'Game A')
    cache.put(test_format(dat_a))
    name = cast('str', _index(cache_dir)[0]['dir'])
    readers = cache_dir / 'readers'
    readers.mkdir()
    stale, orphan = 'a' * 32, 'b' * 32
    (readers / f'{stale}.lock').touch()
    (readers / f'{stale}.json').write_text(json.dumps({'dirs': [name]}))
    (readers / f'{stale}.json.{"c" * 32}.tmp').touch()
    (readers / f'{orphan}.json').write_text(json.dumps({'dirs': [name]}))
    (readers / 'unrelated.txt').touch()
    cache.put(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B')))
    assert not (cache_dir / name).exists()
    assert _pending(cache_dir) == []
    assert _lease_files(cache_dir) == ['unrelated.txt']


@pytest.mark.parametrize('content', ('{', '[]', '{"dirs": 1}'))
def test_invalid_held_lease_defers_deletion(test_format: type[FileDatabase], tmp_path: Path, content: str) -> None:
    '''A held lease that cannot be read MUST keep every directory, and stop doing so once its lock is released.'''
    from frit.core.filelock import FileLock

    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    cache.put(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A')))
    name = cast('str', _index(cache_dir)[0]['dir'])
    readers = cache_dir / 'readers'
    readers.mkdir()
    lease = 'd' * 32
    (readers / f'{lease}.json').write_text(content)
    lock = FileLock(readers / f'{lease}.lock')
    lock.acquire()

    try:
        cache.put(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B')))
        assert (cache_dir / name).exists()
        assert _pending(cache_dir) == [name]
    finally:
        lock.release()

    cache.stat()
    assert not (cache_dir / name).exists()
    assert _lease_files(cache_dir) == []


def test_held_lease_without_json(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''A held lease whose list of directories is gone, as while its process deletes it, MUST NOT keep directories.'''
    from frit.core.filelock import FileLock

    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    cache.put(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A')))
    name = cast('str', _index(cache_dir)[0]['dir'])
    (cache_dir / 'readers').mkdir()

    with FileLock(cache_dir / 'readers' / f'{"e" * 32}.lock'):
        cache.put(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B')))
        assert not (cache_dir / name).exists()


def test_unreadable_lease_directory(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                    caplog: pytest.LogCaptureFixture) -> None:
    '''If the leases cannot be listed, directories MUST be kept.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    cache.put(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A')))
    name = cast('str', _index(cache_dir)[0]['dir'])
    real = os.listdir

    def listdir(path: Any) -> list[str]:
        if str(path).endswith('readers'):
            raise PermissionError('denied')
        return real(path)

    monkeypatch.setattr(os, 'listdir', listdir)
    cache.put(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B')))
    assert (cache_dir / name).exists()
    assert 'Could not read the DAT cache reader leases' in caplog.text


def test_lease_write_failure(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                             caplog: pytest.LogCaptureFixture) -> None:
    '''If the lease cannot be written, the database MUST be loaded directly, with nothing left recorded or locked.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir)
    dat_a = _write(tmp_path / 'a.testdb', 'A', 'Game A')
    cache.put(test_format(dat_a))
    name = cast('str', _index(cache_dir)[0]['dir'])
    real = cast('Callable[[object], None]', getattr(diskcache._Lease, '_Lease__write'))
    failures = [True]

    def write(self: object) -> None:
        if failures:
            raise OSError('disk full')
        real(self)

    with monkeypatch.context() as patch:
        patch.setattr(diskcache._Lease, '_Lease__write', write)
        database = cache.load(dat_a, test_format)
        assert not isinstance(database, DATCache)
        assert 'Could not read the DAT cache' in caplog.text
        assert diskcache._Lease.held(cache_dir, name) == 0
        assert _lease_files(cache_dir) == []

        # A failure to add a directory to an existing lease leaves the lease as it was.
        failures.clear()
        dat_b = _write(tmp_path / 'b.testdb', 'B', 'Game B')
        cache.put(test_format(dat_b))
        reader = cache.load(dat_b, test_format)
        assert isinstance(reader, DATCache)
        failures.append(True)
        assert not isinstance(cache.load(dat_a, test_format), DATCache)
        assert diskcache._Lease.held(cache_dir, name) == 0
        assert _leased_dirs(cache_dir) == [[reader.path.parent.name]]

    # A failure to remove a directory from the lease is logged, and only delays its deletion.
    (extra,) = diskcache._Lease.acquire(cache_dir, (name,))
    failures.append(True)

    with monkeypatch.context() as patch:
        patch.setattr(diskcache._Lease, '_Lease__write', write)
        extra.release()

    assert 'Could not update the DAT cache reader lease' in caplog.text
    assert _leased_dirs(cache_dir) == [sorted((name, reader.path.parent.name))]


def test_reader_in_other_process_defers_deletion(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''A directory locked by a reader of an older version in another process MUST NOT be deleted until that reader is gone.'''
    import subprocess
    import sys

    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    header = cache.store(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A')))
    entry_dir = header.parent
    lock_path = entry_dir.with_name(f'{entry_dir.name}{DIR_LOCK_SUFFIX}')
    # The lock that older versions of load() took on the directory of a cache they opened, held by another process.
    script = (
        'import sys\n'
        'from pathlib import Path\n'
        'from frit.core.filelock import FileLock\n'
        'lock = FileLock(Path(sys.argv[1]), shared=True)\n'
        'lock.acquire()\n'
        'print("locked", flush=True)\n'
        'sys.stdin.read()\n'
    )
    reader = subprocess.Popen(
        [sys.executable, '-c', script, str(lock_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )

    try:
        assert reader.stdout is not None and reader.stdout.readline() == 'locked\n'
        cache.store(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B')))
        assert (entry_dir / HEADER).is_file()
        assert _pending(cache_dir) == [entry_dir.name]
        cache.prune()
        assert entry_dir.exists()
    finally:
        reader.communicate(timeout=10.0)

    cache.prune()
    assert not entry_dir.exists()
    assert _pending(cache_dir) == []


def test_lease_in_other_process_defers_deletion(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''A directory in the lease of another process MUST NOT be deleted until that process is gone, however it exits.'''
    import subprocess
    import sys

    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    entry_dir = cache.store(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A'))).parent
    script = (
        'import os, sys\n'
        'from pathlib import Path\n'
        'from frit.core.dat.diskcache import _Lease\n'
        'readers = _Lease.acquire(Path(sys.argv[1]), (sys.argv[2],))\n'
        'print("leased", flush=True)\n'
        'sys.stdin.readline()\n'
        'os._exit(0)\n'
    )
    reader = subprocess.Popen(
        [sys.executable, '-c', script, str(cache_dir), entry_dir.name], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )

    try:
        assert reader.stdout is not None and reader.stdout.readline() == 'leased\n'
        assert _leased_dirs(cache_dir) == [[entry_dir.name]]
        cache.store(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B')))
        assert (entry_dir / HEADER).is_file()
        assert _pending(cache_dir) == [entry_dir.name]
        cache.prune()
        assert entry_dir.exists()
    finally:
        # The process exits without deleting its lease.
        reader.communicate('\n', timeout=10.0)

    assert len(_lease_files(cache_dir)) == 2
    cache.prune()
    assert not entry_dir.exists()
    assert _pending(cache_dir) == []
    assert _lease_files(cache_dir) == []


def test_invalid_pending_names_ignored(tmp_path: Path) -> None:
    '''Pending directory names that are not plain names of directories in the cache MUST be ignored.'''
    cache_dir = tmp_path / 'cache'
    (cache_dir / 'stale').mkdir(parents=True)
    outside = tmp_path / 'outside'
    outside.mkdir()
    index = {'version': 0, 'entries': [], 'pending': ['..', '../outside', '', '.', 7, 'stale', 'gone']}
    (cache_dir / INDEX_FILE).write_text(json.dumps(index))

    assert DiskCache(cache_dir).stat().entries == 0
    assert outside.exists()
    assert not (cache_dir / 'stale').exists()
    assert _pending(cache_dir) == []

    (cache_dir / INDEX_FILE).write_text(json.dumps({'version': 0, 'entries': [], 'pending': 'stale'}))
    assert DiskCache(cache_dir).stat().entries == 0


def test_undeletable_directory_stays_pending(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A directory that cannot be deleted completely MUST stay pending, so that deleting it is retried.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    entry_dir = cache.store(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A'))).parent
    rmtree = shutil.rmtree

    def keep_cache_directories(path: str | os.PathLike[str], *args: Any, **kwargs: Any) -> None:
        # shutil.rmtree is shared by the whole process, so anything else, such as temporary directories that are
        # cleaned up while this test runs, MUST still be deleted.
        if os.path.commonpath((os.fspath(path), os.fspath(cache_dir))) != os.fspath(cache_dir):
            rmtree(path, *args, **kwargs)

    monkeypatch.setattr('frit.core.dat.diskcache.shutil.rmtree', keep_cache_directories)

    cache.store(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B')))
    assert entry_dir.exists()
    assert _pending(cache_dir) == [entry_dir.name]

    monkeypatch.undo()
    cache.prune()
    assert not entry_dir.exists()
    assert _pending(cache_dir) == []


def _cache_dirs(cache_dir: Path) -> list[str]:
    '''Return the names of the cache directories in a disk cache, not counting the lease directory.'''
    return sorted(p.name for p in cache_dir.iterdir() if p.is_dir() and p.name != 'readers')


def _fail_index_write(monkeypatch: pytest.MonkeyPatch, *, after: int = 0) -> None:
    '''Make every write of a disk cache index after the first `after` raise OSError.'''
    replace = cast('Callable[[DiskCache, str, str], None]', vars(DiskCache)['_DiskCache__replace'])
    calls = 0

    def fail(self: DiskCache, name: str, data: str, /) -> None:
        nonlocal calls

        if name == INDEX_FILE:
            calls += 1

            if calls > after:
                raise OSError('cannot write index')

        replace(self, name, data)

    monkeypatch.setattr(DiskCache, '_DiskCache__replace', fail)


@pytest.mark.parametrize('leased', [False, True])
@pytest.mark.parametrize('replace', [False, True])
def test_index_write_failure_keeps_entries(
    test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, leased: bool, replace: bool,
) -> None:
    '''A failure to write the index MUST leave every entry it names usable, and MUST NOT leave an unindexed directory.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=2)
    dat_a = _write(tmp_path / 'a.testdb', 'A', 'Game A')
    dat_b = _write(tmp_path / 'b.testdb', 'B', 'Game B')
    cache.put(test_format(dat_a))
    cache.put(test_format(dat_b))
    reader = cache.load(dat_a, test_format) if leased else None
    entries = _index(cache_dir)
    dirs = _cache_dirs(cache_dir)

    # Replacing the entry for B, or storing C, which evicts the least recently used entry, removes an entry.
    stored = dat_b if replace else _write(tmp_path / 'c.testdb', 'C', 'Game C')
    _fail_index_write(monkeypatch)

    with pytest.raises(OSError, match='cannot write index'):
        cache.put(test_format(stored))

    monkeypatch.undo()
    assert _index(cache_dir) == entries
    assert _cache_dirs(cache_dir) == dirs

    for dat, name in ((dat_a, 'Game A'), (dat_b, 'Game B')):
        loaded = cache.load(dat, test_format)
        assert isinstance(loaded, DATCache)
        assert [e.name for e in loaded] == [name]

    del reader


def test_removed_directories_deleted_after_index_write(
    test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The directory of a removed entry MUST be deleted, but only once the index without the entry has been written.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    old = cache.store(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A'))).parent
    replace = cast('Callable[[DiskCache, str, str], None]', vars(DiskCache)['_DiskCache__replace'])
    seen: list[bool] = []

    def record(self: DiskCache, name: str, data: str, /) -> None:
        if name == INDEX_FILE:
            seen.append(old.exists())

        replace(self, name, data)

    monkeypatch.setattr(DiskCache, '_DiskCache__replace', record)
    cache.store(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B')))
    assert seen[0]
    assert not old.exists()
    assert not old.with_name(f'{old.name}{DIR_LOCK_SUFFIX}').exists()
    assert _pending(cache_dir) == []
    assert _cache_dirs(cache_dir) == [e['dir'] for e in _index(cache_dir)]


def test_second_index_write_failure_logged(
    test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    '''A failure to write the index after deleting the removed directories MUST be logged, and the names left pending dropped later.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    old = cache.store(test_format(_write(tmp_path / 'a.testdb', 'A', 'Game A'))).parent
    _fail_index_write(monkeypatch, after=1)
    new = cache.store(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B'))).parent
    monkeypatch.undo()
    assert 'cannot write index' in caplog.text
    assert not old.exists()
    assert _pending(cache_dir) == [old.name]
    assert [e['dir'] for e in _index(cache_dir)] == [new.name]

    cache.prune()
    assert _pending(cache_dir) == []


def _rewrite(path: Path, name: str, *entries: str) -> Path:
    '''Replace a test database with a new file, keeping its modification time, so that only its identity changes.'''
    st = path.stat()
    replace_file(_write(path.with_name(f'{path.name}.new'), name, *entries), path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    return path


def test_store_changed_source(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''A database whose file has changed since it was loaded MUST NOT be cached, so that the next load reads the new file.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir)
    dat = _write(tmp_path / 'a.testdb', 'Old', 'Old game')
    database = test_format(dat)
    assert [e.name for e in database] == ['Old game']
    _rewrite(dat, 'New', 'New game')

    with pytest.raises(SourceChanged):
        cache.put(database)

    assert not (cache_dir / INDEX_FILE).exists()
    assert not cache_dir.exists() or _cache_dirs(cache_dir) == []
    loaded = cache.load(dat, test_format)
    assert loaded.name == 'New'
    assert [e.name for e in loaded] == ['New game']


@pytest.mark.parametrize('when', ['write', 'locked'])
def test_store_source_changed_while_storing(
    test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str,
) -> None:
    '''A change to the file while its cache is written, or before the index is locked, MUST keep the entry from being written.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir)
    dat = _write(tmp_path / 'a.testdb', 'Old', 'Old game')
    write_cache = diskcache.write_cache
    read_index = cast('Callable[..., object]', vars(DiskCache)['_DiskCache__read_index'])

    def change_on_write(*args: Any, **kwargs: Any) -> Path:
        header = write_cache(*args, **kwargs)
        _rewrite(dat, 'New', 'New game')
        return header

    def change_on_lock(self: DiskCache, *args: Any) -> object:
        _rewrite(dat, 'New', 'New game')
        return read_index(self, *args)

    if when == 'write':
        monkeypatch.setattr(diskcache, 'write_cache', change_on_write)
    else:
        monkeypatch.setattr(DiskCache, '_DiskCache__read_index', change_on_lock)

    with pytest.raises(SourceChanged):
        cache.put(test_format(dat))

    monkeypatch.undo()
    assert not (cache_dir / INDEX_FILE).exists() or _index(cache_dir) == []
    assert _cache_dirs(cache_dir) == []
    assert cache.load(dat, test_format).name == 'New'


def test_store_dependency_changed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A change to a file a database depends on while its cache is written MUST keep the entry from being written.'''
    dat = _gamedb(tmp_path / 'db')
    cache = DiskCache(tmp_path / 'cache')
    write_cache = diskcache.write_cache

    def change(*args: Any, **kwargs: Any) -> Path:
        header = write_cache(*args, **kwargs)
        (dat.parent / 'gamedb_user.txt').write_text(f'{"1" * 40}\t\tUser\tSYS\n')
        return header

    monkeypatch.setattr(diskcache, 'write_cache', change)

    with pytest.raises(SourceChanged, match='gamedb_user.txt'):
        cache.put(BizHawkGameDB(dat))

    assert _cache_dirs(tmp_path / 'cache') == []


def test_load_reloads_changed_source(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''load() MUST load a database again, and cache that, if its file changes while its cache is written.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir)
    dat = _write(tmp_path / 'a.testdb', 'Old', 'Old game')
    write_cache = diskcache.write_cache
    calls = 0

    def change_once(*args: Any, **kwargs: Any) -> Path:
        nonlocal calls
        calls += 1
        header = write_cache(*args, **kwargs)

        if calls == 1:
            _rewrite(dat, 'New', 'New game')

        return header

    monkeypatch.setattr(diskcache, 'write_cache', change_once)
    loaded = cache.load(dat, test_format)
    assert calls == 2
    assert loaded.name == 'New'
    assert [e.name for e in loaded] == ['New game']
    monkeypatch.undo()

    assert len(_index(cache_dir)) == 1
    assert _cache_dirs(cache_dir) == [e['dir'] for e in _index(cache_dir)]
    cached = cache.load(dat, test_format)
    assert isinstance(cached, DATCache)
    assert cached.name == 'New'


def test_load_source_keeps_changing(
    test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    '''load() MUST return the reloaded database without caching it if the file changes again while it is cached.'''
    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir)
    dat = _write(tmp_path / 'a.testdb', 'Old', 'Old game')
    write_cache = diskcache.write_cache
    names = iter(('Second', 'Third'))

    def change(*args: Any, **kwargs: Any) -> Path:
        header = write_cache(*args, **kwargs)
        _rewrite(dat, next(names), 'Game')
        return header

    monkeypatch.setattr(diskcache, 'write_cache', change)
    loaded = cache.load(dat, test_format)
    assert loaded.name == 'Second'
    assert 'Could not cache' in caplog.text
    assert _cache_dirs(cache_dir) == []


def test_load_interrupted_releases_directory(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An error other than a failure to read the cache MUST propagate from load() without leaving the directory locked.'''
    class Interrupted(BaseException):
        pass

    def interrupted(*args: object, **kwargs: object) -> None:
        raise Interrupted

    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=1)
    dat_a = _write(tmp_path / 'a.testdb', 'A', 'Game A')
    entry_dir = cache.store(test_format(dat_a)).parent
    monkeypatch.setattr(DATCache, '__init__', interrupted)

    with pytest.raises(Interrupted):
        cache.load(dat_a, test_format)

    cache.store(test_format(_write(tmp_path / 'b.testdb', 'B', 'Game B')))
    assert not entry_dir.exists()
    assert _pending(cache_dir) == []


def test_load_cached(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''load_cached() MUST load every cached database with the index read once, leaving out the others.'''
    dats = [_write(tmp_path / f'{n}.testdb', str(n), f'Game {n}') for n in range(4)]
    cache = DiskCache(tmp_path / 'cache')

    for dat in dats[:3]:
        cache.store(test_format(dat))

    header = cache.lookup(dats[0], test_format.META.id)
    assert header is not None
    _age(dats[1], 60)
    reads: list[None] = []
    real = cast('Callable[..., object]', vars(DiskCache)['_DiskCache__read_index'])

    def read_index(self: DiskCache, *args: object) -> object:
        reads.append(None)
        return real(self, *args)

    monkeypatch.setattr(DiskCache, '_DiskCache__read_index', read_index)
    targets = ((dats[0], test_format), (dats[1], test_format), (dats[2], test_format), (dats[3], test_format), (header, DATCache),
               (tmp_path / 'missing.testdb', test_format), (dats[2], test_format))
    loaded = cache.load_cached(targets)
    assert len(reads) == 1
    assert sorted(loaded) == [0, 2, 6]
    assert [[entry.name for entry in loaded[n]] for n in (0, 2, 6)] == [['Game 0'], ['Game 2'], ['Game 2']]
    assert all(isinstance(database, DATCache) for database in loaded.values())
    # The outdated entry is removed.
    assert [e['path'] for e in _index(tmp_path / 'cache')] == [str(dats[0].absolute()), str(dats[2].absolute())]
    assert cache.load_cached(((dats[3], test_format),)) == {}
    assert len(reads) == 2
    assert cache.load_cached(()) == {}
    assert len(reads) == 2


@pytest.mark.parametrize('stage', ('lock', 'open'))
def test_load_cached_interrupted_releases_directories(
    test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str,
) -> None:
    '''An error other than a failure to read the cache MUST propagate from load_cached() without leaving directories locked.'''
    import frit.core.dat.diskcache as diskcache

    class Interrupted(BaseException):
        pass

    cache_dir = tmp_path / 'cache'
    cache = DiskCache(cache_dir, max_entries=2)
    dats = [_write(tmp_path / f'{n}.testdb', str(n), f'Game {n}') for n in range(4)]
    dirs = [cache.store(test_format(dat)).parent for dat in dats[:2]]
    calls: list[None] = []

    with pytest.MonkeyPatch.context() as patch:
        if stage == 'lock':
            def acquire(*args: object) -> None:
                raise Interrupted

            patch.setattr(diskcache._Lease, 'acquire', acquire)
        else:
            real_init = DATCache.__init__

            def init(self: DATCache, *args: Any, **kwargs: Any) -> None:
                calls.append(None)

                if len(calls) > 1:
                    raise Interrupted

                real_init(self, *args, **kwargs)

            patch.setattr(DATCache, '__init__', init)

        with pytest.raises(Interrupted):
            cache.load_cached([(dat, test_format) for dat in dats[:2]])

    import gc

    gc.collect()

    for dat in dats[2:]:
        cache.store(test_format(dat))

    assert not any(directory.exists() for directory in dirs)
    assert _pending(cache_dir) == []


@pytest.mark.parametrize('name', ('..', '.', '', '../outside', 'nested/dir'))
def test_invalid_entry_directories_ignored(test_format: type[FileDatabase], tmp_path: Path, name: str) -> None:
    '''Entries whose directory is not a plain name of a directory in the cache MUST be ignored, and never deleted.'''
    cache_dir = tmp_path / 'cache'
    cache_dir.mkdir()
    outside = tmp_path / 'outside'
    (outside / 'kept').mkdir(parents=True)
    (cache_dir / 'nested' / 'dir').mkdir(parents=True)
    dat = _write(tmp_path / 'a.testdb', 'A', 'Game')
    entry = {'path': str(dat), 'format': 'frit-test-db', 'dir': name, 'modified': 0, 'read': 0}
    (cache_dir / INDEX_FILE).write_text(json.dumps({'version': 0, 'entries': [entry]}))
    cache = DiskCache(cache_dir)

    # The entry is outdated, so it would be removed and its directory deleted if it were used.
    assert cache.lookup(dat, 'frit-test-db') is None
    cache.prune()
    assert cache.stat().entries == 0
    assert (outside / 'kept').is_dir()
    assert (cache_dir / 'nested' / 'dir').is_dir()
    assert tmp_path.is_dir()
