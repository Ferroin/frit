# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for persistent ROM report storage.'''

import json
import sqlite3

from compression import zstd
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from frit.core.rom.infocache import ROMInfoCache, ROMInfoEntry, _encode_report
from frit.core.util import path_fingerprint
lazy from tests.helpers import require_symlinks

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.infocache import ROMInfoCompression
    from frit.core.types.info import SafeInfoProp


def test_prune(tmp_path: Path) -> None:
    '''Prune missing and invalid reports before live LRU entries, then reclaim pages.'''
    database = tmp_path / 'info.sqlite3'
    cache = ROMInfoCache(database, max_entries=8, compression='never')
    for key in ('old', 'recent', 'missing', 'invalid'):
        source = tmp_path / key
        source.touch()
        cache.put(key, source, ROMInfoEntry(
            revision='', version='test', format_id='test', plugins={'plugins.test:rom': '2'},
            dependencies=((source, path_fingerprint(source)),), required=(source,),
            report={1: 'number', '1': 'string', '~1': key * 50_000}, selected=(), hashes={},
        ))

    (tmp_path / 'missing').unlink()
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE report SET encoding = 'unknown' WHERE key = 'invalid'")
        db.execute("UPDATE report SET accessed = 0 WHERE key = 'old'")
        db.execute("UPDATE report SET accessed = 1 WHERE key = 'recent'")
    initial_size = database.stat().st_size

    assert ROMInfoCache(database, max_entries=2).prune().removed == 2
    assert cache.get('old') is not None
    entry = cache.get('recent')
    assert entry is not None
    assert entry.report == {1: 'number', '1': 'string', '~1': 'recent' * 50_000}
    assert cache.get('missing') is None
    assert cache.get('invalid') is None
    assert database.stat().st_size < initial_size

    assert ROMInfoCache(database, max_entries=1).prune().removed == 1
    assert cache.get('old') is None
    assert cache.get('recent') is not None

@pytest.mark.parametrize(('size', 'compressed_size', 'expected', 'attempted'), (
    (512, 10, 'json', False),
    (513, 10, 'json-zstd', True),
    (1000, 991, 'json', True),
    (1000, 990, 'json-zstd', True),
    (1000, 989, 'json-zstd', True),
))
def test_auto_compression(size: int, compressed_size: int, expected: str, attempted: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Automatic mode MUST enforce the size and savings thresholds and use Zstd level 1.'''
    calls = []

    def compress(data: bytes, *, level: int) -> bytes:
        calls.append((len(data), level))
        return bytes(compressed_size)

    monkeypatch.setattr(zstd, 'compress', compress)
    # Each non-ASCII letter takes six bytes in the serialized JSON.
    count, remainder = divmod(size - 11, 6)
    encoding, _ = _encode_report({'data': 'é' * count + 'a' * remainder}, 'auto')
    assert encoding == expected
    assert calls == ([(size, 1)] if attempted else [])


def test_mixed_report_encodings(tmp_path: Path) -> None:
    '''Both encodings MUST remain readable and survive pruning in every mode.'''
    database = tmp_path / 'info.sqlite3'
    source = tmp_path / 'game'
    source.touch()
    small: SafeInfoProp = {'name': 'Game'}
    large: SafeInfoProp = {'name': 'Game' * 1000}
    cases: tuple[tuple[str, ROMInfoCompression, SafeInfoProp], ...] = (
        ('plain', 'never', large), ('compressed', 'always', small), ('automatic', 'auto', large), ('corrupt', 'always', small),
    )
    for key, policy, report in cases:
        ROMInfoCache(database, max_entries=8, compression=policy).put(key, source, ROMInfoEntry(
            revision='', version='test', format_id='test', plugins={}, required=(source,),
            dependencies=((source, path_fingerprint(source)),), report=report, selected=(), hashes={},
        ))

    with closing(sqlite3.connect(database)) as db, db:
        assert db.execute('SELECT key, encoding, typeof(metadata) FROM report ORDER BY key').fetchall() == [
            ('automatic', 'json-zstd', 'blob'), ('compressed', 'json-zstd', 'blob'),
            ('corrupt', 'json-zstd', 'blob'), ('plain', 'json', 'text'),
        ]
        db.execute('UPDATE report SET metadata = ? WHERE key = ?', (b'corrupt frame', 'corrupt'))

    policies: tuple[ROMInfoCompression, ...] = ('auto', 'always', 'never')
    for policy in policies:
        cache = ROMInfoCache(database, max_entries=8, compression=policy)
        for key, expected in (('plain', large), ('compressed', small), ('automatic', large)):
            entry = cache.get(key)
            assert entry is not None
            assert entry.report == expected
        assert cache.get('corrupt') is None

    assert ROMInfoCache(database, max_entries=8).prune().removed == 1
    assert cache.stat()[0] == 3

def test_concurrent_publication(tmp_path: Path) -> None:
    '''A rebuild MUST only replace the previously observed revision, even after a miss.'''
    database = tmp_path / 'info.sqlite3'
    source = tmp_path / 'game'
    source.touch()
    first = ROMInfoCache(database, max_entries=8)
    second = ROMInfoCache(database, max_entries=8)
    initial = ROMInfoEntry(
        revision='', version='old', format_id='test', plugins={}, required=(source,),
        dependencies=((source, path_fingerprint(source)),), report={}, selected=None, hashes={},
    )
    revision, entry = first.lookup('game')
    assert revision is None and entry is None
    second.put('game', source, initial)
    first.put('game', source, replace(initial, version='late'), previous=revision)
    stored = first.get('game')
    assert stored is not None and stored.version == 'old'

    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE report SET encoding = 'broken' WHERE key = 'game'")
    revision, entry = first.lookup('game')
    assert revision == stored.revision and entry is None
    second.put('game', source, replace(initial, version='new'), previous=revision)
    first.put('game', source, replace(initial, version='late'), previous=revision)
    stored = first.get('game')
    assert stored is not None and stored.version == 'new'

def test_prune_validates_hash_rows(tmp_path: Path) -> None:
    '''Pruning and reads MUST agree on malformed hash data and allow absent digests.'''
    database = tmp_path / 'info.sqlite3'
    source = tmp_path / 'game'
    source.touch()
    cache = ROMInfoCache(database, max_entries=8)
    entry = ROMInfoEntry(
        revision='', version='test', format_id='test', plugins={}, required=(source,),
        dependencies=((source, path_fingerprint(source)),), report={'hashes': {}},
        selected=('sha1', 'crc32'), hashes={(('hashes',), 'sha1'): 'digest'},
    )
    damaged = ('selection', 'string-path', 'missing-target', 'wrong-algorithm', 'missing-row')
    for key in ('available', 'unavailable', *damaged):
        cache.put(key, source, replace(entry, hashes={}) if key == 'unavailable' else entry)

    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE report SET selected = ? WHERE key = 'selection'", ('[1]',))
        db.execute("UPDATE hash SET location = ? WHERE entry = 'string-path'", ('"hashes"',))
        db.execute("UPDATE hash SET location = ? WHERE entry = 'missing-target'", ('["missing","hashes"]',))
        db.execute("UPDATE hash SET algorithm = 'md5' WHERE entry = 'wrong-algorithm'")
        db.execute("DELETE FROM hash WHERE entry = 'missing-row'")

    assert all(cache.get(key) is None for key in damaged)
    assert cache.prune().removed == len(damaged)
    assert cache.stat()[0] == 2
    available = cache.get('available')
    unavailable = cache.get('unavailable')
    assert available is not None and available.hashes == entry.hashes
    assert unavailable is not None and unavailable.hashes == {}

def test_capacity_prune_removes_a_batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Capacity pruning MUST count missing sources toward the removal target and avoid unnecessary VACUUM.'''
    database = tmp_path / 'info.sqlite3'
    source = tmp_path / 'game'
    source.touch()
    entry = ROMInfoEntry(
        revision='', version='test', format_id='test', plugins={}, required=(source,),
        dependencies=((source, path_fingerprint(source)),), report={}, selected=None, hashes={},
    )
    cache = ROMInfoCache(database, max_entries=250)
    for index in range(250):
        cache.put(f'{index:03}', source, entry)
    missing = tmp_path / 'missing'
    with closing(sqlite3.connect(database)) as db, db:
        db.execute('UPDATE report SET accessed = 0 WHERE key = ?', ('001',))
        db.execute('UPDATE report SET source = ? WHERE key = ?', (str(missing), '200'))

    statements: list[str] = []
    from frit.core.sqlite import connect

    def trace(path: Path) -> sqlite3.Connection:
        db = connect(path)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr('frit.core.rom.infocache.connect', trace)
    cache.put('250', source, entry)
    assert cache.stat()[0] == 249
    assert cache.get('001') is None
    assert cache.get('200') is None
    assert cache.get('250') is not None
    assert 'VACUUM' not in statements
    assert cache.prune().removed == 0
    assert 'VACUUM' in statements


def test_capacity_prune_reclaims_free_pages(tmp_path: Path) -> None:
    '''Automatic pruning MUST vacuum when removing an entry frees enough pages.'''
    database = tmp_path / 'info.sqlite3'
    source = tmp_path / 'game'
    source.touch()
    entry = ROMInfoEntry(
        revision='', version='test', format_id='test', plugins={}, required=(source,),
        dependencies=((source, path_fingerprint(source)),), report={}, selected=None, hashes={},
    )
    cache = ROMInfoCache(database, max_entries=1, compression='never')
    cache.put('large', source, replace(entry, report={'data': 'x' * 524_288}))
    _, large_size = cache.stat()
    with closing(sqlite3.connect(database)) as db, db:
        db.execute('UPDATE report SET accessed = 0')
    cache.put('small', source, entry)
    count, small_size = cache.stat()
    assert count == 1
    assert small_size < large_size
    with closing(sqlite3.connect(database)) as db:
        assert db.execute('PRAGMA freelist_count').fetchone()[0] == 0

def test_dependency_link_retarget(tmp_path: Path) -> None:
    '''A symlink retarget MUST invalidate the cache even when the old target still exists.'''
    first = tmp_path / 'first'
    second = tmp_path / 'second'
    first.touch()
    second.touch()
    alias = tmp_path / 'alias'
    require_symlinks()
    alias.symlink_to(first)
    cache = ROMInfoCache(tmp_path / 'info.sqlite3', max_entries=8)
    cache.put('game', first, ROMInfoEntry(
        revision='', version='test', format_id='test', plugins={}, required=(alias,),
        dependencies=((alias, path_fingerprint(alias)),), report={}, selected=None, hashes={},
    ))
    entry = cache.get('game')
    assert entry is not None
    assert entry.required == (first.resolve(),)
    assert entry.dependencies == ((first.resolve(), path_fingerprint(first.resolve())),)

    alias.unlink()
    alias.symlink_to(second)
    assert cache.get('game') is None
    assert cache.prune().removed == 1


@pytest.mark.parametrize('damage', ('extra-field', 'fingerprint', 'backing-path', 'plugin-version', 'relative-path'))
def test_lookup_recovers_from_invalid_manifest(tmp_path: Path, damage: str) -> None:
    database = tmp_path / 'info.sqlite3'
    source = tmp_path / 'game'
    source.touch()
    cache = ROMInfoCache(database, max_entries=8)
    entry = ROMInfoEntry(
        revision='', version='old', format_id='test', plugins={'module:plugin': '1'}, required=(source,),
        dependencies=((source, path_fingerprint(source)),), report={'title': 'old'}, selected=(), hashes={},
    )
    cache.put('game', source, entry)
    original = cache.get('game')
    assert original is not None
    with closing(sqlite3.connect(database)) as db, db:
        manifest = json.loads(db.execute("SELECT manifest FROM report WHERE key = 'game'").fetchone()[0])
        match damage:
            case 'extra-field':
                manifest.append([])
            case 'fingerprint':
                manifest[1][0][1][1] = 'invalid-device'
            case 'backing-path':
                manifest[1][0][1][0] = str(tmp_path / 'unrelated')
            case 'plugin-version':
                manifest[2]['module:plugin'] = 1
            case 'relative-path':
                manifest[1][0][0] = 'relative'
        db.execute('UPDATE report SET manifest = ? WHERE key = ?', (json.dumps(manifest), 'game'))

    revision, stored = cache.lookup('game')
    assert revision == original.revision
    assert stored is None
    fresh = replace(entry, version='new', report={'title': 'fresh'})
    cache.put('game', source, fresh, previous=revision)
    recovered = cache.get('game')
    assert recovered is not None
    assert recovered.version == 'new'
    assert recovered.report == fresh.report


def test_infocache_edge_cases(tmp_path: Path) -> None:
    '''Cover path validation, report decoding, _hash_target list traversal, schema version error, max_entries=0, and missing-source prune.'''
    from frit.core.rom.infocache import _decode_report, _hash_target, _normalize_dependency, _path

    with pytest.raises(ValueError, match='Invalid ROM cache path'):
        _path('/a/../b')

    with pytest.raises(ValueError, match='Invalid ROM report'):
        _decode_report('json', '[]')

    assert not _hash_target({}, ())
    assert not _hash_target({}, ('other',))
    assert _hash_target({'items': [{'hashes': {}}]}, ('items', 0, 'hashes'))
    assert not _hash_target({'items': []}, ('items', 5, 'hashes'))

    assert _normalize_dependency(tmp_path / 'missing', None)[1] is None

    # Unsupported schema version
    bad_db = tmp_path / 'bad_schema.sqlite3'
    with closing(sqlite3.connect(bad_db)) as conn:
        conn.execute('PRAGMA user_version = 99')
    bad_cache = ROMInfoCache(bad_db, max_entries=8)
    with pytest.raises(sqlite3.DatabaseError, match='Unsupported ROM info cache schema'):
        bad_cache.prune()

    # max_entries=0 put is a no-op
    zero_cache = ROMInfoCache(tmp_path / 'zero.sqlite3', max_entries=0)
    src = tmp_path / 'rom.bin'
    src.write_bytes(b'1234')
    req = tmp_path / 'req.bin'
    req.write_bytes(b'5678')
    entry = ROMInfoEntry(
        revision='',
        version='test',
        format_id='raw',
        plugins={},
        dependencies=((src, path_fingerprint(src)),),
        required=(req,),
        report={'size': 4},
        selected=(),
        hashes={},
    )
    zero_cache.put('k', src, entry)
    assert zero_cache.get('k') is None

    # prune() removes entry whose required source no longer exists
    cache = ROMInfoCache(tmp_path / 'cache.sqlite3', max_entries=8)
    cache.put('k', src, entry)
    req.unlink()
    result = cache.prune()
    assert result.removed == 1

