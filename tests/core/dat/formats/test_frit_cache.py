# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.formats.frit_cache.

   The cache layout is defined by frit, as documented in
   frit.core.dat.formats.frit_cache. Caches are made from databases in the test
   format from conftest.py, and must behave exactly like them.'''

import json

from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import zlib

lazy from compression import zstd
lazy from shutil import copyfile
lazy from threading import Thread

import pytest

from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.formats import frit_cache
lazy from frit.core.dat.formats.frit_cache import (
    FORMAT,
    HEADER,
    INDEX,
    INDEX_APPLICATION_ID,
    DATCache,
    decode_entry,
    decode_extra,
    decode_metadata,
    encode_entry,
    encode_extra,
    encode_metadata,
    write_cache,
)
lazy from frit.core.dat.match import MatchKind, MatchSubject
lazy from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, SupportStatus
lazy from frit.core.formats.arcade.arcade import ArcadeROM
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.core.dat.base import FileDatabase
    from frit.core.dat.match import DatabaseMatch
    from frit.core.types.info import InfoProp


def _write(path: Path, *lines: str) -> Path:
    path.write_text('\n'.join(('FRITTESTDB', *lines)) + '\n')
    return path


def _hashes(data: bytes) -> dict[str, str]:
    return {
        'crc32': f'{zlib.crc32(data):08x}',
        'md5': hashlib.md5(data, usedforsecurity=False).hexdigest(),
        'sha1': hashlib.sha1(data, usedforsecurity=False).hexdigest(),
    }


@pytest.fixture
def small_chunks(monkeypatch: pytest.MonkeyPatch) -> int:
    '''Write caches with two entries per chunk, so that small databases span several chunks.'''
    monkeypatch.setattr(frit_cache, 'CHUNK_SIZE', 2)
    return 2


def _database(test_format: type[FileDatabase], tmp_path: Path, data: bytes) -> FileDatabase:
    hashes = _hashes(data)
    return test_format(_write(
        tmp_path / 'db.testdb',
        'name=Test DB', 'version=1',
        'entry|Filler 0|||', 'item|f0.bin|1|crc32=00000000|||',
        'entry|Filler 1||SER-9|supported', 'item|f1.bin||crc32=00000001|nodump|SER-8|disk',
        'entry|Partial|||', f'item|game.sms|{len(data)}|crc32={hashes["crc32"]}|||', 'item|other.sms|1|crc32=00000000|||',
        'entry|Filler 2|||', 'item|f2.bin|1|crc32=00000002|||',
        'entry|Exact|||', f'item|game.sms|{len(data)}|crc32={hashes["crc32"]};sha1={hashes["sha1"]}|||',
        'entry|RA|||', f'item|x.bin||retroachievements_hash={hashes["md5"]}|||',
        'entry|game|||', 'item|named.bin|1|crc32=00000003|||',
    ))


def _rom(get_test_data: Callable[[str], Path], tmp_path: Path) -> tuple[SMSModern, bytes]:
    path = tmp_path / 'game.sms'
    copyfile(get_test_data('synthetic.sms'), path)
    return SMSModern(path), path.read_bytes()


def _summary(matches: tuple[DatabaseMatch, ...]) -> list[tuple[object, ...]]:
    '''Summarize matches, describing matched files by the part of the ROM they matched, since each match uses new views.'''
    return [(
        m.entry, m.index, m.kind, tuple((i.item, None if i.view is None else i.view.view.part, i.matched) for i in m.items),
        m.identifiers, m.support, m.weak, m.bad_dump,
    ) for m in matches]


def _check_cache_files(directory: Path) -> None:
    '''A complete cache has a header and index, and SQLite may retain an empty rollback journal.'''
    files = {path.name: path for path in directory.iterdir()}
    journal = files.pop(f'{INDEX}-journal', None)
    if journal is not None:
        assert journal.stat().st_size == 0
    assert set(files) == {HEADER, INDEX}


def test_round_trip(test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, small_chunks: int) -> None:
    '''A cache MUST hold the same metadata and entries, in the same order, as the database it was written from.'''
    _, data = _rom(get_test_data, tmp_path)
    database = _database(test_format, tmp_path, data)
    header = write_cache(database, tmp_path / 'cache', source={'path': '/x/db.testdb', 'format': 'frit-test-db'})
    cache = DATCache(header)

    assert header == tmp_path / 'cache' / HEADER
    _check_cache_files(header.parent)
    assert json.loads(header.read_bytes())['format'] == FORMAT
    assert cache.metadata == database.metadata
    assert cache.name == database.name
    assert len(cache) == len(database) == 7
    assert tuple(cache) == tuple(database)
    assert cache[-1] == database[-1]
    assert cache[1:4] == database[1:4]
    assert cache[1].items[0].kind is ItemKind.DISK
    assert cache[1].support is SupportStatus.SUPPORTED
    assert cache.entries_named('Exact') == database.entries_named('Exact')
    assert cache._entries == database._entries
    assert cache.chunk_size == 2
    assert cache.source == {'path': '/x/db.testdb', 'format': 'frit-test-db'}
    assert cache.info['source'] == {'path': '/x/db.testdb', 'format': 'frit-test-db'}
    assert cache.info['entries'] == 7

    older_header = json.loads(header.read_bytes())
    del older_header['match']
    header.write_text(json.dumps(older_header))
    assert tuple(DATCache(header)) == tuple(database)

    with pytest.raises(IndexError):
        cache[7]

    with pytest.raises(IndexError):
        cache[-8]


def test_fallback_name(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''A cache MUST be named like the database it was written from when its metadata does not name it.'''
    database = test_format(_write(tmp_path / 'Unnamed.testdb', 'entry|Game|||'))
    cache = DATCache(write_cache(database, tmp_path / 'cache'))

    assert cache.name == 'Unnamed'
    assert cache.source is None
    assert cache.info['source'] is None


def test_empty(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''A cache of a database with no entries MUST have no chunks.'''
    cache = DATCache(write_cache(test_format(_write(tmp_path / 'db.testdb', 'name=Empty')), tmp_path / 'cache'))

    assert len(cache) == 0
    assert tuple(cache) == ()


def test_registration(tmp_path: Path) -> None:
    '''The format MUST be registered and detected from the header of a cache.'''
    assert DATABASE_REGISTRY[FORMAT] is DATCache
    assert DATCache.META.id == 'frit-dat-cache-v1'

    header = tmp_path / HEADER
    header.write_text('{"format":"frit-dat-cache-v1"}')
    other = tmp_path / 'other.json'
    other.write_text('{"format":"something-else"}')

    assert DATCache.file_match(header) is FormatMatch.FULL_MATCH
    assert DATCache.file_match(other) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('header', (
    '{"format":"frit-dat-cache-v1"}',
    '{"format":"frit-dat-cache-v1","metadata":{},"entries":-1,"chunk_size":100,"source":null}',
    '{"format":"frit-dat-cache-v1","metadata":{},"entries":1,"chunk_size":0,"source":null}',
    '{"format":"frit-dat-cache-v1","metadata":[],"entries":1,"chunk_size":1,"source":null}',
    '{"format":"frit-dat-cache-v1","metadata":{},"entries":"1","chunk_size":1,"source":null}',
    '{"format":"frit-dat-cache-v1" nope',
))
def test_invalid_header(tmp_path: Path, header: str) -> None:
    '''Malformed headers MUST be rejected.'''
    path = tmp_path / HEADER
    path.write_text(header)

    with pytest.raises(InvalidFormat):
        DATCache(path)


def test_invalid_files(test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, small_chunks: int) -> None:
    '''Chunks that are corrupt or do not match the header MUST be rejected when read.'''
    import sqlite3

    from contextlib import closing

    _, data = _rom(get_test_data, tmp_path)
    header = write_cache(_database(test_format, tmp_path, data), tmp_path / 'cache')

    with closing(sqlite3.connect(header.parent / INDEX, isolation_level=None)) as db:
        db.executemany('UPDATE chunks SET data = ? WHERE id = ?', (
            (b'garbage', 0),
            (zstd.compress(b'[{"name":"only one"}]'), 1),
            (zstd.compress(b'[{"nope":1},{"nope":2}]'), 2),
        ))
    cache = DATCache(header)

    for index in (0, 2, 4):
        with pytest.raises(InvalidFormat):
            cache[index]


@pytest.mark.parametrize('damage', (
    'missing', 'garbage', 'application_id', 'format', 'unsized', 'no meta', 'no hashes',
))
def test_invalid_index(test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, damage: str) -> None:
    '''Match indexes that are missing, corrupt, or not identified as indexes of this format MUST be rejected when used.'''
    import sqlite3

    from contextlib import closing

    rom, data = _rom(get_test_data, tmp_path)
    header = write_cache(_database(test_format, tmp_path, data), tmp_path / 'cache')
    index = header.parent / INDEX
    statements = {
        'application_id': 'PRAGMA application_id = 1',
        'format': "UPDATE meta SET value = 'frit-dat-cache-v0' WHERE key = 'format'",
        'unsized': "UPDATE meta SET value = 2 WHERE key = 'unsized'",
        'no meta': 'DROP TABLE meta',
        'no hashes': 'DROP TABLE hashes',
    }

    if damage == 'missing':
        index.unlink()
    elif damage == 'garbage':
        index.write_bytes(b'garbage' * 100)
    else:
        with closing(sqlite3.connect(index, isolation_level=None)) as db:
            db.execute(statements[damage])

    with pytest.raises(InvalidFormat, match='match index'):
        DATCache(header).match(rom)


def test_index_contents(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''The match index MUST be an SQLite database identifying itself, holding every lookup table, with hexadecimal values as bytes.'''
    import sqlite3

    from contextlib import closing

    database = test_format(_write(
        tmp_path / 'db.testdb',
        'name=Index',
        'entry|Game A|||',
        'item|Game A.bin|4|crc32=0a0b0c0d;libretro_crc=0a0b0c0d#crc;retroachievements_hash=ABC||SERIAL-1|',
        'entry|Game B|||',
        'item|b.bin||crc32=0a0b0c0d|||',
    ))
    header = write_cache(database, tmp_path / 'cache')

    with closing(sqlite3.connect(header.parent / INDEX)) as db:
        assert db.execute('PRAGMA application_id').fetchone() == (INDEX_APPLICATION_ID,)
        assert dict(db.execute('SELECT key, value FROM meta')) == {'format': FORMAT, 'unsized': 1}
        names = dict(db.execute('SELECT id, name FROM hash_names'))
        assert sorted(names.values()) == ['crc32', 'libretro_crc', 'retroachievements_hash']
        assert [(names[n], v, e, i) for n, v, e, i in db.execute('SELECT * FROM hashes ORDER BY name, entry')] == [
            ('crc32', bytes.fromhex('0a0b0c0d'), 0, 0),
            ('crc32', bytes.fromhex('0a0b0c0d'), 1, 0),
            ('libretro_crc', '0a0b0c0d#crc', 0, 0),
            ('retroachievements_hash', 'abc', 0, 0),
        ]
        assert list(db.execute('SELECT size FROM sizes')) == [(4,)]
        assert list(db.execute('SELECT * FROM serials')) == [('serial-1', 0)]
        assert list(db.execute('SELECT * FROM names')) == [('b', 1), ('game a', 0), ('game b', 1)]

    with DATCache(header)._open_index() as index:
        assert index.hash_names == frozenset({'crc32', 'libretro_crc', 'retroachievements_hash'})
        assert index.unsized
        assert index.has_size(4) and not index.has_size(5)
        assert index.locations('crc32', '0a0b0c0d') == ((0, 0), (1, 0))
        assert index.locations('crc32', '0A0B0C0D') == ()
        assert index.locations('libretro_crc', '0a0b0c0d#crc') == ((0, 0),)
        assert index.locations('retroachievements_hash', 'abc') == ((0, 0),)
        assert index.locations('sha1', '0a0b0c0d') == ()
        assert index.serial_entries('serial-1') == (0,)
        assert index.serial_entries('serial-1') == (0,)
        assert index.serial_entries('missing') == ()
        assert index.name_entries('game b') == (1,)
        assert index.name_entries('b') == (1,)
        assert index.name_entries('missing') == ()


def test_chunks_loaded_lazily(test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, small_chunks: int,
                              monkeypatch: pytest.MonkeyPatch) -> None:
    '''Chunks MUST only be read when needed, and at most `mem_entries` of them MUST be kept in memory.'''
    _, data = _rom(get_test_data, tmp_path)
    header = write_cache(_database(test_format, tmp_path, data), tmp_path / 'cache')
    reads: list[str] = []
    decompress = zstd.decompress

    def counted(raw: bytes) -> bytes:
        ret = decompress(raw)
        reads.append(ret[:20].decode())
        return ret

    monkeypatch.setattr(zstd, 'decompress', counted)
    cache = DATCache(header, mem_entries=2)

    assert cache.mem_entries == 2
    assert len(cache) == 7
    assert reads == []

    cache[0]
    cache[1]
    cache[2]
    assert len(reads) == 2

    cache[4]
    cache[0]
    assert len(reads) == 4

    reads.clear()
    assert len(tuple(cache.stream())) == 7
    assert len(reads) == 2
    assert tuple(cache.stream()) == tuple(DATCache(header))
    reads.clear()
    cache[0]
    cache[4]
    assert reads == []

    assert DATCache(header, mem_entries=None).mem_entries is None
    assert DATCache(header).mem_entries == 16


def test_match(test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, small_chunks: int) -> None:
    '''Matching against a cache MUST give the same results as matching against the database it was written from.'''
    rom, data = _rom(get_test_data, tmp_path)
    database = _database(test_format, tmp_path, data)
    cache = DATCache(write_cache(database, tmp_path / 'cache'))

    for minimum in MatchKind:
        expected = _summary(database.match(rom, minimum=minimum))
        assert _summary(cache.match(rom, minimum=minimum)) == expected

    names = [match.entry.name for match in cache.match(rom, minimum=MatchKind.NAME)]
    assert names == ['Exact', 'Partial', 'RA', 'game']
    assert all(match.database is cache for match in cache.match(rom))


@pytest.mark.parametrize('selected', (('crc32',), ('sha512',), ('md5', 'sha512'), ('sha3_256', 'sha1'), ('sha256',), ()))
def test_match_selected_hashes(
    test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, small_chunks: int, selected: tuple[str, ...],
) -> None:
    '''Matching by selected hashes MUST give the same results from the cache as from the source, alone and in batches.'''
    rom, data = _rom(get_test_data, tmp_path)
    values = {name: hashlib.new(name, data, usedforsecurity=False).hexdigest() for name in ('md5', 'sha1', 'sha512', 'sha3_256')}
    values['crc32'] = _hashes(data)['crc32']
    recorded: tuple[dict[str, str], ...] = (
        {'crc32': values['crc32'], 'sha512': values['sha512']},
        {'md5': '0' * 32, 'sha512': values['sha512']},
        {'sha3_256': values['sha3_256']},
        {'sha1': '0' * 40, 'crc32': values['crc32']},
    )
    lines = []
    for i, hashes in enumerate(recorded):
        lines += [f'entry|{i}|||', f'item|x.sms|{len(data)}|{";".join(f"{k}={v}" for k, v in hashes.items())}|||']

    database = test_format(_write(tmp_path / 'db.testdb', *lines))
    disk = DiskCache(tmp_path / 'cache')
    disk.store(database)
    cache = disk.load_cached(((database.path, test_format),))[0]
    expected = [
        str(i) for i, hashes in enumerate(recorded)
        if (common := hashes.keys() & set(selected)) and all(hashes[name] == values[name] for name in common)
    ]

    matches = database.match_subject(MatchSubject(rom, selected))
    assert [match.entry.name for match in matches] == expected
    assert _summary(cache.match_subject(MatchSubject(rom, selected))) == _summary(matches)
    batch = cache.match_subjects(tuple(MatchSubject(rom, selected) for _ in range(2)))
    assert [_summary(result) for result in batch] == [_summary(matches)] * 2
    assert cache.recorded_hashes == database.recorded_hashes == {'crc32', 'md5', 'sha1', 'sha3_256', 'sha512'}


def test_match_without_hashes_skips_index(
    test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The index MUST NOT be opened when no hashes are selected and nothing else can match, even at a recorded size.'''
    rom, data = _rom(get_test_data, tmp_path)
    path = _write(tmp_path / 'db.testdb', 'entry|Game|||', f'item|game.sms|{len(data)}|crc32={_hashes(data)["crc32"]}|||')
    disk = DiskCache(tmp_path / 'cache')
    disk.store(test_format(path))
    cache = disk.load_cached(((path, test_format),))[0]

    assert [match.entry.name for match in cache.match_subject(MatchSubject(rom))] == ['Game']
    monkeypatch.setattr(DATCache, '_open_index', lambda *_args: pytest.fail('The index was opened'))
    assert cache.match_subject(MatchSubject(rom, ())) == ()
    assert cache.match_subjects((MatchSubject(rom, ()), MatchSubject(rom, ()))) == ((), ())


def test_match_disk_without_sha1(
    test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The cache MUST NOT read CHD headers or open its index for disks unless SHA-1 is selected.'''
    game = tmp_path / 'game'
    game.mkdir()
    copyfile(get_test_data('chd-hard-disk.chd'), game / 'disk.chd')
    overall = bytes.fromhex('35ab87fb 6232a836 2085d92e 4fa38b56 9103cb2d').hex()
    path = _write(tmp_path / 'db.testdb', 'entry|Disk|||', f'item|disk||sha1={overall}|||disk')
    disk = DiskCache(tmp_path / 'cache')
    disk.store(test_format(path))
    cache = disk.load_cached(((path, test_format),))[0]
    rom = ArcadeROM(game)

    assert [match.entry.name for match in cache.match_subject(MatchSubject(rom, ('sha1',)))] == ['Disk']
    monkeypatch.setattr('frit.core.dat.match.read_header_sha1', lambda *_args: pytest.fail('CHD header was read'))
    monkeypatch.setattr(DATCache, '_open_index', lambda *_args: pytest.fail('The index was opened'))
    assert cache.match_subject(MatchSubject(rom, ('md5',))) == ()


def test_disk_cache_chunks(
    test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, small_chunks: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Chunks MUST match the source, and the index MUST be reused across calls and threads.'''
    import sqlite3

    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import Mock

    rom, data = _rom(get_test_data, tmp_path)
    database = _database(test_format, tmp_path, data)
    disk = DiskCache(tmp_path / 'cache')
    header = disk.store(database)
    _check_cache_files(header.parent)

    cache = disk.load_cached(((database.path, test_format),))[0]
    assert tuple(cache) == tuple(database)
    assert cache[2] == database[2]

    connect = Mock(wraps=sqlite3.connect)
    monkeypatch.setattr(sqlite3, 'connect', connect)
    with ThreadPoolExecutor(max_workers=1) as executor:
        for minimum in MatchKind:
            matches = executor.submit(cache.match, rom, minimum=minimum).result()
            assert _summary(matches) == _summary(database.match(rom, minimum=minimum))
    connect.assert_not_called()


def test_match_subjects_batches_queries_and_chunks(
    test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, small_chunks: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Bulk matching MUST preserve scalar results while sharing queries and candidate chunks.'''
    import sqlite3

    from frit.core.sqlite import connect

    rom, data = _rom(get_test_data, tmp_path)
    database = _database(test_format, tmp_path, data)
    header = write_cache(database, tmp_path / 'cache')
    subjects = (MatchSubject(rom), MatchSubject(rom), MatchSubject(rom))
    expected = tuple(_summary(database.match_subject(subject, minimum=MatchKind.NAME)) for subject in subjects)
    statements: list[str] = []

    def traced(path: str, *, uri: bool, read_only: bool, check_same_thread: bool) -> sqlite3.Connection:
        db = connect(path, uri=uri, read_only=read_only, check_same_thread=check_same_thread)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr('frit.core.dat.formats.frit_cache.connect', traced)
    cache = DATCache(header, mem_entries=1)
    assert cache.match_subjects(()) == ()
    matches = cache.match_subjects(subjects, minimum=MatchKind.NAME)
    assert tuple(_summary(result) for result in matches) == expected
    assert sum('SELECT wanted.ord' in query for query in statements) == 1
    assert sum('FROM chunks' in query for query in statements) == 1
    assert all(match.database is cache for result in matches for match in result)


def test_match_size_prefilter(
    test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A wrong size MUST skip the index only where it cannot hide a match.'''
    import sqlite3

    from unittest.mock import Mock

    rom, data = _rom(get_test_data, tmp_path)
    path = _write(tmp_path / 'sized.testdb', 'entry|game|||', f'item|game.sms|{len(data) + 1}|crc32={_hashes(data)["crc32"]}|||')
    disk = DiskCache(tmp_path / 'cache')
    disk.store(test_format(path))
    cache = disk.load_cached(((path, test_format),))[0]
    connect = Mock(wraps=sqlite3.connect)
    monkeypatch.setattr(sqlite3, 'connect', connect)

    assert cache.match(rom, minimum=MatchKind.IDENTIFIER) == ()
    connect.assert_not_called()
    assert [match.kind for match in cache.match(rom, minimum=MatchKind.NAME)] == [MatchKind.NAME]
    connect.assert_called_once()

    class SerialSubject(MatchSubject):
        __slots__ = ()

        @property
        def serial(self: SerialSubject) -> str:
            return 'SERIAL'

    serial = _write(tmp_path / 'serial.testdb', 'entry|Serial match||SERIAL|', 'item|wrong-size.bin|1|crc32=00000000|||')
    disk.store(test_format(serial))
    serial_cache = disk.load_cached(((serial, test_format),))[0]
    subject = SerialSubject(rom)
    assert [match.kind for match in serial_cache.match_subject(subject)] == [MatchKind.IDENTIFIER]
    assert serial_cache.match_subject(subject, minimum=MatchKind.PARTIAL) == ()


@pytest.mark.parametrize('legacy', (False, True))
def test_match_disk_at_unlisted_size(
    test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, legacy: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Scalar and batch lookups MUST find header matches with both current and older unsized indexes.'''
    import sqlite3

    from contextlib import closing

    game = tmp_path / 'game'
    game.mkdir()
    copyfile(get_test_data('chd-hard-disk.chd'), game / 'disk.chd')
    (game / 'chip.bin').write_bytes(b'unlisted size')
    overall = bytes.fromhex('35ab87fb 6232a836 2085d92e 4fa38b56 9103cb2d').hex()
    path = _write(
        tmp_path / 'db.testdb',
        'entry|Disk|||', f'item|disk||sha1={overall}|||disk',
        'entry|ROM with same digest|||', f'item|chip.bin|1|sha1={overall}|||',
    )
    disk = DiskCache(tmp_path / 'cache')
    header = disk.store(test_format(path))
    if legacy:
        with closing(sqlite3.connect(header.parent / INDEX)) as db, db:
            db.execute("UPDATE meta SET value = 1 WHERE key = 'unsized'")
        contents = json.loads(header.read_text())
        contents['match']['sizes'] = None
        header.write_text(json.dumps(contents))

    cache = disk.load_cached(((path, test_format),))[0]
    with cache._open_index() as index:
        assert index.unsized is legacy

    subjects = tuple(MatchSubject(ArcadeROM(game)) for _ in range(2))
    expected = [('Disk', MatchKind.DERIVED)]
    assert [(match.entry.name, match.kind) for match in cache.match_subject(subjects[0])] == expected
    assert [
        [(match.entry.name, match.kind) for match in result] for result in cache.match_subjects(subjects)
    ] == [expected, expected]

    if not legacy:
        def unexpected_lookup(*args: object) -> None:
            pytest.fail('EXACT matching with unlisted sizes must skip the CHD header and cache index')

        monkeypatch.setattr('frit.core.dat.match.read_header_sha1', unexpected_lookup)
        monkeypatch.setattr(DATCache, '_open_index', unexpected_lookup)
        fresh = tuple(MatchSubject(ArcadeROM(game)) for _ in range(2))
        assert cache.match_subject(fresh[0], minimum=MatchKind.EXACT) == ()
        assert cache.match_subjects(fresh, minimum=MatchKind.EXACT) == ((), ())


def test_match_reads_only_candidates(test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path,
                                     small_chunks: int, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Matching MUST use chunks already in memory first, and MUST only read the chunks holding entries that may match.'''
    rom, data = _rom(get_test_data, tmp_path)
    cache = DATCache(write_cache(_database(test_format, tmp_path, data), tmp_path / 'cache'), mem_entries=1)
    read: list[int] = []
    original = getattr(DATCache, '_DATCache__load_chunk')

    def counted(self: DATCache, number: int, index: object = None) -> object:
        read.append(number)
        return original(self, number, index)

    monkeypatch.setattr(DATCache, '_DATCache__load_chunk', counted)
    cache[5]
    read.clear()

    assert [match.entry.name for match in cache.match(rom, minimum=MatchKind.IDENTIFIER)] == ['Exact', 'Partial', 'RA']
    assert read == [1]


def test_match_without_candidates(test_format: type[FileDatabase], tmp_path: Path, small_chunks: int,
                                  monkeypatch: pytest.MonkeyPatch) -> None:
    '''Matching a ROM that the match index shows cannot match MUST NOT read any chunk.'''
    database = test_format(_write(tmp_path / 'db.testdb', 'entry|A|||', 'item|a.bin|1|crc32=00000000|||'))
    cache = DATCache(write_cache(database, tmp_path / 'cache'))
    read: list[int] = []
    original = getattr(DATCache, '_DATCache__load_chunk')

    def counted(self: DATCache, number: int) -> object:
        read.append(number)
        return original(self, number)

    monkeypatch.setattr(DATCache, '_DATCache__load_chunk', counted)

    class _Subject:
        __slots__ = ()

        views = ()
        serial = None
        rom = type('R', (), {'path': tmp_path / 'nothing.bin'})()

        def identifier(self: _Subject, name: str) -> None:
            return None

    assert cache.match_subject(cast('MatchSubject', _Subject()), minimum=MatchKind.NAME) == ()
    assert read == []


@pytest.mark.parametrize('value', (
    None, True, 3, 1.5, 'text', b'\x00\xff', ('a', 1), ['b'], frozenset({1}), {2},
    frozendict({'k': 'v'}), {'k': ('v',)}, frozendict({'a': 1, 'b': 2}), frozendict({1: 'int key'}), frozendict({'$bytes': 'not bytes'}),
))
def test_extra_round_trip(value: object) -> None:
    '''Extra metadata values MUST survive encoding as JSON, with sequences as tuples, sets as frozensets, and mappings as frozendicts.'''
    restored = decode_extra(json.loads(json.dumps(encode_extra(cast('InfoProp', value)))))

    match value:
        case list():
            assert restored == tuple(value)
        case set():
            assert restored == frozenset(value)
        case dict():
            assert restored == frozendict(value)
            assert isinstance(restored, frozendict)
        case _:
            assert restored == value
            assert type(restored) is type(value)


def test_extra_unsupported(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Extra metadata that cannot be stored MUST be rejected.'''
    with pytest.raises(ValueError, match='Cannot store'):
        encode_extra(cast('InfoProp', object()))

    with pytest.raises(ValueError, match='Cannot store'):
        encode_metadata(DatabaseMetadata(extra=frozendict({'x': ItemKind.ROM})))


def test_metadata_round_trip() -> None:
    '''Every metadata field MUST survive encoding.'''
    metadata = DatabaseMetadata(
        name='n', description='d', version='v', date='2026', author='a', homepage='h', url='u', comment='c', category='cat',
        extra=frozendict({'x': frozendict({'y': 'z'})}),
    )

    assert decode_metadata(json.loads(json.dumps(encode_metadata(metadata)))) == metadata
    assert encode_metadata(DatabaseMetadata()) == {}


def test_entry_round_trip() -> None:
    '''Every field of entries and their files MUST survive encoding, and fields with default values MUST be omitted.'''
    entry = DatabaseEntry(
        name='Game', description='A game', parent='Parent', category='Games', serials=frozenset({'S-2', 'S-1'}),
        identifiers=frozendict({'id': '1'}), support=SupportStatus.NO_CONTENT, extra=frozendict({'region': ('USA',)}),
        items=(
            EntryItem(name='a.bin'),
            EntryItem(
                name='b.bin', size=4, hashes=frozendict({'crc32': '00000000'}), kind=ItemKind.DISK, dump_status=DumpStatus.BAD,
                support=SupportStatus.SUPPORTED, serial='S-3', extra=frozendict({'merge': 'x'}),
            ),
        ),
    )
    encoded = encode_entry(entry)

    assert decode_entry(json.loads(json.dumps(encoded))) == entry
    assert encoded['serials'] == ['S-1', 'S-2']
    assert cast('list[dict[str, object]]', encoded['items'])[0] == {'name': 'a.bin'}
    assert encode_entry(DatabaseEntry(name='Bare')) == {'name': 'Bare'}

    with pytest.raises(InvalidFormat, match='must be an object'):
        decode_entry({'name': 'Bad', 'extra': []})


def test_load_entries(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Loading the entries through the FileDatabase interface MUST read every chunk.'''
    database = test_format(_write(tmp_path / 'db.testdb', 'entry|A|||', 'entry|B|||'))
    cache = DATCache(write_cache(database, tmp_path / 'cache'))

    with open(cache.path, 'rb') as file:
        assert cache._load_entries(file) == tuple(database)


@pytest.mark.parametrize('value', (
    {'$map': [[1.5, 'float key']]}, {'$map': [[['list'], 'list key']]},
    {'$map': [None]}, {'$map': [['short']]}, {'$map': ['ab']}, {'$map': None},
    {'$set': None}, {'$set': [object()]}, {'$bytes': None}, {'$bytes': '!'},
    {'$unknown': 'value'}, {'$map': [], 'other': 1}, {1: 'integer object key'},
    object(), b'bytes', (1, 2),
))
def test_extra_invalid(value: object) -> None:
    '''Stored extra metadata that encode_extra() cannot produce MUST be rejected.'''
    with pytest.raises(InvalidFormat):
        decode_extra(value)


def test_invalid_source(tmp_path: Path) -> None:
    '''Headers with an invalid source MUST be rejected.'''
    path = tmp_path / HEADER

    for source in ('"x"', '{"path":1}'):
        path.write_text(f'{{"format":"frit-dat-cache-v1","metadata":{{}},"entries":0,"chunk_size":1,"source":{source}}}')

        with pytest.raises(InvalidFormat, match='source'):
            DATCache(path)


def test_load_without_detection(
    test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, small_chunks: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Loading a cache, reading its entries, and matching against it MUST NOT detect formats.'''
    from frit.core.dat import base
    from frit.core.types.format import _RegistryBase

    rom, data = _rom(get_test_data, tmp_path)
    database = _database(test_format, tmp_path, data)
    expected = _summary(database.match(rom, minimum=MatchKind.NAME))
    header = write_cache(database, tmp_path / 'cache')

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError('format detection was used')

    monkeypatch.setattr(_RegistryBase, 'detect_format', fail)
    monkeypatch.setattr(base, 'get_node', fail)
    monkeypatch.setattr(base, 'open_file', fail)
    cache = DATCache(header, mem_entries=1)
    assert tuple(cache) == tuple(database)
    assert cache[len(cache) - 1] == database[len(database) - 1]
    assert cache._entries == tuple(database)
    assert _summary(cache.match(rom, minimum=MatchKind.NAME)) == expected


def test_load_from_archive_rejected(test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A cache header inside an archive MUST NOT be loaded, as caches are only read from the filesystem.'''
    import zipfile

    _, data = _rom(get_test_data, tmp_path)
    header = write_cache(_database(test_format, tmp_path, data), tmp_path / 'cache')
    archive = tmp_path / 'cache.zip'
    with zipfile.ZipFile(archive, 'w') as zf:
        zf.write(header, HEADER)

    with pytest.raises(OSError):
        DATCache(archive / HEADER)


def test_release_index_in_finalizer() -> None:
    '''Releasing an index MUST NOT deadlock in a thread that holds the lock of the idle indexes.

       _release_index() runs as a finalizer, which garbage collection can
       run while its thread holds that lock.'''
    released: list[bool] = []

    def finalize() -> None:
        with frit_cache._IDLE_INDEXES_LOCK:
            frit_cache._release_index(object(), lambda: released.append(True))

    thread = Thread(target=finalize, daemon=True)
    thread.start()
    thread.join(10)
    assert not thread.is_alive()
    assert released == [True]
