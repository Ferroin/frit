# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.collection, using the test database format from conftest.py.'''

from typing import TYPE_CHECKING, NoReturn, cast
lazy import gzip
lazy import json
lazy import os
lazy import re
lazy import threading
lazy import zlib

lazy from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
lazy from io import BytesIO
lazy from multiprocessing import get_context
lazy from types import new_class
lazy from zipfile import ZipFile

import pytest

from frit.core.dat import collection
from frit.core.dat.match import MatchKind, MatchSubject
lazy from frit.core.dat.collection import DatabaseCollection, ScanError, populate_cache, safe_member
lazy from frit.core.dat.diskcache import DiskCache, _Index
lazy from frit.core.dat.filter import EntryFilter
lazy from frit.core.dat.formats.frit_cache import HEADER, DATCache, write_cache
lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.core.rom.base import ROMFile, ROMView, ROMViewRole
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.types.format import InvalidFormat
lazy from tests.helpers import UNDERIVED_META, IdentifierROM, query_dat_index, read_dat_index, require_symlinks

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping
    from concurrent.futures import Executor, Future
    from pathlib import Path
    from typing import Self

    from frit.core.dat.base import FileDatabase
    from frit.core.dat.diskcache import PruneResult, StoreResult
    from frit.core.dat.match import DatabaseMatch
    from frit.core.rom.base import ROM


@pytest.fixture(params=('sequential', 'threads'))
def executor(request: pytest.FixtureRequest) -> Iterator[Executor | None]:
    '''Process files one at a time, and again in parallel with a thread pool.'''
    if request.param == 'sequential':
        yield None
        return

    with ThreadPoolExecutor(max_workers=4) as pool:
        yield pool


def _db(name: str, *lines: str) -> bytes:
    return '\n'.join(('FRITTESTDB', f'name={name}', *lines)).encode('utf-8') + b'\n'


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / 'dats'
    (root / 'sub').mkdir(parents=True)
    (root / 'b.testdb').write_bytes(_db('B'))
    (root / 'a.testdb.gz').write_bytes(gzip.compress(_db('A')))
    (root / 'notes.txt').write_text('not a database\n')
    (root / 'sub' / 'c.testdb').write_bytes(_db('C'))

    with ZipFile(root / 'pack.zip', 'w') as output:
        output.writestr('d.testdb', _db('D'))
        output.writestr('e.testdb', _db('E'))
        output.writestr('readme.txt', 'not a database\n')

    return root


def test_scan(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Scanning MUST load every database in sorted order, including those in archives and subdirectories.'''
    root = _tree(tmp_path)
    found = DatabaseCollection.scan(root)

    assert [database.name for database in found] == ['A', 'B', 'D', 'E', 'C']
    assert all(isinstance(database, test_format) for database in found)
    assert cast('FileDatabase', found[2]).path == root / 'pack.zip' / 'd.testdb'
    assert found.errors == ()
    assert [database.name for database in DatabaseCollection.scan(root, recursive=False)] == ['A', 'B', 'D', 'E']
    assert [database.name for database in DatabaseCollection.scan(root / 'b.testdb')] == ['B']
    assert [database.name for database in DatabaseCollection.scan(root, skip_container_formats=('zip', 'gzip'))] == ['B', 'C']
    assert len(DatabaseCollection.scan(root, skip_formats=('frit-test-db',))) == 0


def test_scan_errors(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Databases that cannot be loaded MUST be recorded as errors, or raised if strict, and unreadable files skipped.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'bad.testdb').write_bytes(b'FRITTESTDB\nname=\xff\n')
    (root / 'good.testdb').write_bytes(_db('Good'))
    found = DatabaseCollection.scan(root)

    assert [database.name for database in found] == ['Good']
    assert [error.path for error in found.errors] == [root / 'bad.testdb']
    assert isinstance(found.errors[0].error, UnicodeDecodeError)
    assert found.errors[0].info == {'path': root / 'bad.testdb', 'error': str(found.errors[0].error)}

    with pytest.raises(UnicodeDecodeError):
        DatabaseCollection.scan(root, strict=True)

    def broken(*args: object) -> None:
        raise FRITException('broken')

    monkeypatch.setattr(collection, '_detect', broken)
    assert len(DatabaseCollection.scan(root)) == 0


def test_collection(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Collections MUST act as immutable sequences of databases that can be combined and searched by name.'''
    root = _tree(tmp_path)
    first = DatabaseCollection.scan(root, recursive=False)
    error = ScanError(path=root, error=ValueError('x'))
    second = DatabaseCollection([test_format(root / 'sub' / 'c.testdb')], errors=[error])
    combined = first + second

    assert [database.name for database in combined] == ['A', 'B', 'D', 'E', 'C']
    assert combined.errors == (error,)
    assert combined[1:3] == (first[1], first[2])
    assert combined.by_name('C') == (second[0],)
    assert combined.by_name('missing') == ()
    assert first.__add__(object()) is NotImplemented
    assert combined.info == {'databases': ('A', 'B', 'D', 'E', 'C'), 'errors': (error.info,)}
    assert len(DatabaseCollection()) == 0


def test_match(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Matches from every database MUST be combined, strongest first and then in database order.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'a.testdb').write_bytes(_db('A', 'entry|Game|||', 'item|game.bin|1|crc32=00000000|||'))
    (root / 'b.testdb').write_bytes(_db('B', 'entry|Serial||SER-1|', 'item|x.bin|1|crc32=00000000|||'))
    (root / 'c.testdb').write_bytes(_db('C', 'entry|Other|||', 'item|game.bin|1|crc32=00000000|||'))
    found = DatabaseCollection.scan(root)

    class FakeROM:
        __slots__ = ()

        META = UNDERIVED_META
        path = root / 'game.bin'
        serial = 'SER-1'
        hashes = {'retroachievements_hash': '', 'libretro_crc': ''}
        match_views = ()
        match_unreproducible: frozenset[str] = frozenset()

    subject = MatchSubject(cast('ROM', FakeROM()))

    assert [(match.database.name, match.kind) for match in found.match_subject(subject)] == [('B', MatchKind.IDENTIFIER)]
    assert [(match.database.name, match.kind) for match in found.match_subject(subject, minimum=MatchKind.NAME)] == [
        ('B', MatchKind.IDENTIFIER),
        ('A', MatchKind.NAME),
        ('C', MatchKind.NAME),
    ]


@pytest.fixture(params=('direct', 'cached'))
def derived_collection(request: pytest.FixtureRequest, test_format: type[FileDatabase], tmp_path: Path) -> DatabaseCollection:
    '''Databases of which the first has no identifiers, and the others list different libretro IDs.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'a.testdb').write_bytes(_db('Hashes', 'entry|game|||', 'item|a.bin|1|crc32=00000000|||'))
    (root / 'b.testdb').write_bytes(_db('Other', 'entry|Other|||', 'item|b.bin||libretro_crc=other|||'))
    (root / 'c.testdb').write_bytes(_db(
        'Derived', 'entry|Filler|||', 'item|c.bin||libretro_crc=filler|||', 'entry|By derived ID|||', 'item|c.bin||libretro_serial=serial|||',
    ))
    (root / 'd.testdb').write_bytes(_db('Direct', 'entry|By ID|||', 'item|d.bin||libretro_crc=crc|||'))
    if request.param == 'direct':
        return DatabaseCollection.scan(root)
    disk_cache = DiskCache(tmp_path / 'cache')
    DatabaseCollection.scan(root, disk_cache=disk_cache)
    found = DatabaseCollection.scan(root, disk_cache=disk_cache)
    assert all(isinstance(database, DATCache) for database in found)
    return found


@pytest.mark.parametrize(('libretro_id', 'derived_id', 'derived_first', 'minimum', 'expected', 'computed'), (
    # The first ID is found, so the other one is not computed, even though it is in another database.
    ('CRC', 'SERIAL', True, MatchKind.DERIVED_IDENTIFIER, [('Derived', 'DERIVED_IDENTIFIER')], 'D'),
    ('CRC', 'SERIAL', False, MatchKind.DERIVED_IDENTIFIER, [('Direct', 'IDENTIFIER')], 'L'),
    # The first ID is in none of the databases, or the ROM does not have it.
    ('CRC', 'MISSING', True, MatchKind.DERIVED_IDENTIFIER, [('Direct', 'IDENTIFIER')], 'DL'),
    ('CRC', 'Not Supported', True, MatchKind.DERIVED_IDENTIFIER, [('Direct', 'IDENTIFIER')], 'DL'),
    ('MISSING', 'SERIAL', False, MatchKind.DERIVED_IDENTIFIER, [('Derived', 'DERIVED_IDENTIFIER')], 'LD'),
    ('MISSING', 'MISSING', True, MatchKind.DERIVED_IDENTIFIER, [], 'DL'),
    # The IDs are equal, so the match is as strong as that of a format with a single ID.
    ('SERIAL', 'SERIAL', False, MatchKind.DERIVED_IDENTIFIER, [('Derived', 'IDENTIFIER')], 'L'),
    # Matches by the derived ID are not wanted, so it is not computed.
    ('CRC', 'SERIAL', True, MatchKind.IDENTIFIER, [('Direct', 'IDENTIFIER')], 'L'),
    ('MISSING', 'SERIAL', False, MatchKind.IDENTIFIER, [], 'L'),
    # Matches by name are kept if an ID is only found in the second step.
    ('MISSING', 'SERIAL', False, MatchKind.NAME, [('Derived', 'DERIVED_IDENTIFIER'), ('Hashes', 'NAME')], 'LD'),
))
def test_match_derived_identifier(
    libretro_id: str, derived_id: str, derived_first: bool, minimum: MatchKind, expected: list[tuple[str, str]], computed: str,
    derived_collection: DatabaseCollection, tmp_path: Path,
) -> None:
    '''All databases MUST be searched for the first of the libretro IDs of a ROM before the other one is computed.'''
    names = [{'L': 'libretro_crc', 'D': 'libretro_derived_id'}[name] for name in computed]

    def subject() -> tuple[MatchSubject, IdentifierROM]:
        rom = IdentifierROM(libretro_id, derived_id, derived_first=derived_first, path=tmp_path / 'game.isz')
        return MatchSubject(cast('ROM', rom)), rom

    single, single_rom = subject()
    assert [(match.database.name, match.kind.name) for match in derived_collection.match_subject(single, minimum=minimum)] == expected
    assert single_rom.computed == names

    batch = tuple(subject() for _ in range(3))
    for matches in derived_collection.match_subjects(tuple(item for item, _ in batch), minimum=minimum):
        assert [(match.database.name, match.kind.name) for match in matches] == expected
    assert [rom.computed for _, rom in batch] == [names] * 3


def test_match_derived_identifier_batch(derived_collection: DatabaseCollection, tmp_path: Path) -> None:
    '''The ROMs of a batch MUST each get their own matches, and only those that need it MUST have another ID computed.'''
    roms = [
        IdentifierROM(libretro_id, derived_id, derived_first=derived_first, path=tmp_path / 'other.gcm')
        for libretro_id, derived_id, derived_first in (
            ('CRC', 'SERIAL', True), ('CRC', 'MISSING', True), ('OTHER', 'SERIAL', False), ('MISSING', 'SERIAL', False),
        )
    ]
    results = derived_collection.match_subjects(tuple(MatchSubject(cast('ROM', rom)) for rom in roms))
    assert [[(match.entry.name, match.kind) for match in matches] for matches in results] == [
        [('By derived ID', MatchKind.DERIVED_IDENTIFIER)], [('By ID', MatchKind.IDENTIFIER)], [('Other', MatchKind.IDENTIFIER)],
        [('By derived ID', MatchKind.DERIVED_IDENTIFIER)],
    ]
    assert [len(rom.computed) for rom in roms] == [1, 2, 1, 2]
    match, = results[0]
    assert match.identifiers == {'libretro_derived_id'}
    assert [(item.view, item.matched) for item in match.items] == [(None, {'libretro_derived_id'})]


def test_match_derived_identifier_filtered(derived_collection: DatabaseCollection, tmp_path: Path) -> None:
    '''An identifier MUST count as found if the filter rejects the entry it is recorded for.'''
    rom = IdentifierROM('CRC', 'SERIAL', derived_first=True, path=tmp_path / 'other.isz')
    filtered = derived_collection.with_filter(EntryFilter(exclude=(re.compile('derived'),)))
    result = filtered.match_subject_filtered(MatchSubject(cast('ROM', rom)))
    assert result.matches == ()
    assert [match.entry.name for match in result.filtered] == ['By derived ID']
    assert rom.computed == ['libretro_derived_id']


@pytest.mark.parametrize('minimum', (MatchKind.DERIVED_IDENTIFIER, MatchKind.NAME))
def test_match_derived_identifier_unrecorded(minimum: MatchKind, derived_collection: DatabaseCollection, tmp_path: Path) -> None:
    '''Neither of the libretro IDs MUST be computed if no database has any.'''
    rom = IdentifierROM('CRC', 'SERIAL', derived_first=True, path=tmp_path / 'other.isz')
    subject = MatchSubject(cast('ROM', rom))
    assert DatabaseCollection((derived_collection[0],)).match_subjects((subject, subject), minimum=minimum) == ((), ())
    assert rom.computed == []


@pytest.mark.parametrize('derived_first', (False, True))
@pytest.mark.parametrize('cached', (False, True))
def test_match_derived_identifier_strength(cached: bool, derived_first: bool, test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Finding the derived libretro ID of a ROM MUST NOT weaken a match by its data or serial number, or lose one in another database.'''
    data = b'data'
    crc = f'{zlib.crc32(data):08x}'
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'a.testdb').write_bytes(_db(
        'A', 'entry|Exact|||', f'item|x.bin|4|crc32={crc}|||',
        'entry|Exact and ID|||', f'item|x.bin|4|crc32={crc};libretro_crc=serial|||',
        'entry|Partial and ID|||', f'item|x.bin|4|crc32={crc};libretro_crc=serial|||', 'item|y.bin|4|crc32=00000000|||',
        'entry|Serial and ID||SER-1|', 'item|x.bin||libretro_crc=serial|||', 'entry|ID|||', 'item|x.bin||libretro_crc=serial|||',
    ))
    (root / 'b.testdb').write_bytes(_db('B', 'entry|Exact|||', f'item|x.bin|4|crc32={crc}|||'))
    disk_cache = DiskCache(tmp_path / 'cache') if cached else None
    DatabaseCollection.scan(root, disk_cache=disk_cache)
    found = DatabaseCollection.scan(root, disk_cache=disk_cache)
    view = ROMView(name='x.bin', role=ROMViewRole.STORED, data=ROMFile(file=BytesIO(data), name='x.bin'), part='raw')
    rom = IdentifierROM('CRC', 'SERIAL', derived_first=derived_first, path=tmp_path / 'x.isz', views=(view,), serial='SER-1')
    subject = MatchSubject(cast('ROM', rom))

    derived = {'libretro_derived_id'}
    for matches in (found.match_subject(subject), *found.match_subjects((subject, subject))):
        assert [(match.database.name, match.entry.name, match.kind.name, match.identifiers) for match in matches] == [
            ('A', 'Exact', 'EXACT', set()), ('A', 'Exact and ID', 'EXACT', derived), ('B', 'Exact', 'EXACT', set()),
            ('A', 'Partial and ID', 'PARTIAL', derived), ('A', 'Serial and ID', 'IDENTIFIER', {'serial', *derived}),
            ('A', 'ID', 'DERIVED_IDENTIFIER', derived),
        ]


def test_match_overridden(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''A database whose match_subject() only takes the parameters of earlier plugin API versions MUST work in a collection.'''
    path = tmp_path / 'db.testdb'
    path.write_bytes(_db('DB', 'entry|By ID|||', 'item|x.bin||libretro_crc=crc|||'))
    match = test_format.match_subject

    def match_subject(self: FileDatabase, subject: MatchSubject, /, *, minimum: MatchKind = MatchKind.IDENTIFIER) -> tuple[DatabaseMatch, ...]:
        return match(self, subject, minimum=minimum)

    overridden = new_class('Overridden', (test_format,), {'base': True}, lambda ns: ns.update({'__slots__': (), 'match_subject': match_subject}))
    rom = IdentifierROM('CRC', 'SERIAL', derived_first=True, path=tmp_path / 'game.isz')
    matches = DatabaseCollection((overridden(path),)).match_subject(MatchSubject(cast('ROM', rom)))
    assert [(found.entry.name, found.kind) for found in matches] == [('By ID', MatchKind.IDENTIFIER)]


def test_without_hashes(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The databases recording none of the given hashes MUST be found from the match index, also in the disk cache.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'a.testdb').write_bytes(_db('A', 'entry|G|||', 'item|a.bin|1|crc32=00000000;md5=0|||', 'item|b.bin|1|sha512=0|||'))
    (root / 'b.testdb').write_bytes(_db('B', 'entry|G|||', 'item|a.bin|1|crc32=00000000|||'))
    (root / 'c.testdb').write_bytes(_db('Identifiers', 'entry|G|||', 'item|a.bin||retroachievements_hash=0|||'))
    (root / 'd.testdb').write_bytes(_db('Empty'))
    (root / 'e.testdb').write_bytes(_db('Serials', 'entry|G|||', 'item|a.bin||libretro_serial=0|||'))
    disk_cache = DiskCache(tmp_path / 'cache')
    direct = DatabaseCollection.scan(root)
    DatabaseCollection.scan(root, disk_cache=disk_cache)
    cached = DatabaseCollection.scan(root, disk_cache=disk_cache)
    assert all(isinstance(database, DATCache) for database in cached)
    monkeypatch.setattr(DATCache, '_entries', property(lambda _self: pytest.fail('Entries were read')))

    for databases in (direct, cached):
        found = {
            hashes: [database.name for database in databases.without_hashes(hashes)]
            for hashes in (('sha512',), ('md5', 'crc32'), ('sha256',), ())
        }
        assert found == {
            ('sha512',): ['B', 'Empty'],
            ('md5', 'crc32'): ['Empty'],
            ('sha256',): ['A', 'B', 'Empty'],
            (): ['A', 'B', 'Empty'],
        }


def test_without_hashes_unreadable(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Databases that cannot be read MUST be left out, as matching against them reports the error.'''
    path = tmp_path / 'a.testdb'
    path.write_bytes(_db('A', 'entry|G|||', 'item|a.bin|1|crc32=00000000|||'))
    databases = DatabaseCollection((test_format(path),))
    path.unlink()

    assert databases.without_hashes(('md5',)) == ()


def test_filtered_match(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Matches of entries rejected by the filter MUST be left out, and found separately in their order.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'a.testdb').write_bytes(_db('A', 'entry|Game (USA)|||', 'item|game.bin|1|crc32=00000000|||'))
    (root / 'b.testdb').write_bytes(_db('B', 'entry|Game (Japan)||SER-1|', 'item|x.bin|1|crc32=00000000|||'))
    (root / 'c.testdb').write_bytes(_db('C', 'entry|Game (Europe)|||', 'item|game (europe).bin|1|crc32=00000000|||'))
    usa = EntryFilter(exclude=(re.compile('Japan'),))
    found = DatabaseCollection.scan(root).with_filter(usa)

    class FakeROM:
        __slots__ = ()

        META = UNDERIVED_META
        path = root / 'game.bin'
        serial = 'SER-1'
        hashes = {'retroachievements_hash': '', 'libretro_crc': ''}
        match_views = ()
        match_unreproducible: frozenset[str] = frozenset()

    subject = MatchSubject(cast('ROM', FakeROM()))
    assert found.entry_filter == usa
    assert found.match_subject(subject) == ()
    assert [match.database.name for match in found.match_subject(subject, minimum=MatchKind.NAME)] == ['A']
    result = found.match_subject_filtered(subject, minimum=MatchKind.NAME)
    assert [match.database.name for match in result.matches] == ['A']
    assert [match.database.name for match in result.filtered] == ['B']
    batch = found.match_subjects_filtered((subject, subject))
    assert [[match.database.name for match in r.filtered] for r in batch] == [['B'], ['B']]
    assert found.match_subjects((subject,)) == ((),)
    assert [(position, index, entry.name, passed) for position, index, entry, passed in found.entries()] == [
        (0, 0, 'Game (USA)', True), (1, 0, 'Game (Japan)', False), (2, 0, 'Game (Europe)', True),
    ]

    unfiltered = found.with_filter(EntryFilter())
    assert unfiltered.entry_filter is None
    assert unfiltered.match_subject_filtered(subject).filtered == ()
    assert [passed for *_, passed in unfiltered.entries()] == [True, True, True]
    assert [database.name for database in found + found] == ['A', 'B', 'C', 'A', 'B', 'C']
    assert (found + found).entry_filter == usa

    with pytest.raises(ValueError, match='different entry filters'):
        found + unfiltered


def test_populate_cache(test_format: type[FileDatabase], tmp_path: Path, executor: Executor | None) -> None:
    '''populate_cache() MUST add, skip, update, force-update, evict, and report broken/missing entries.'''
    dats = tmp_path / 'dats'
    dats.mkdir()
    dat_a = dats / 'a.testdb'
    dat_b = dats / 'b.testdb'
    dat_a.write_bytes(_db('A', 'entry|Game A|||', 'item|a.bin|1|crc32=00000001|||'))
    dat_b.write_bytes(_db('B', 'entry|Game B|||', 'item|b.bin|1|crc32=00000002|||'))

    # A frit DAT cache directory under `dats` should be skipped, not cached into `cache`.
    write_cache(test_format(dat_a), dats / 'cached')

    cache = DiskCache(tmp_path / 'cache', max_entries=2)
    first = populate_cache(dats, cache, executor=executor)
    assert first.added == 2
    assert first.updated == 0
    assert first.evicted == 0
    assert first.broken == 0
    assert first.missing == 0
    assert first.errors == ()

    # Re-running without changes skips up-to-date entries.
    second = populate_cache(dats, cache, executor=executor)
    assert second.added == 0
    assert second.updated == 0
    assert second.evicted == 0

    # With force=True, up-to-date entries are re-parsed and updated.
    forced = populate_cache(dats, cache, force=True, executor=executor)
    assert forced.added == 0
    assert forced.updated == 2
    assert forced.evicted == 0

    # Using B leaves A as the only unused entry, as storing them in advance does not count as using them.
    assert cache.lookup(dat_b, 'frit-test-db') is not None

    # Adding a third DAT with max_entries=2 evicts 1 unused entry.
    dat_c = tmp_path / 'c.testdb'
    dat_c.write_bytes(_db('C', 'entry|Game C|||', 'item|c.bin|1|crc32=00000003|||'))
    evicted = populate_cache(dat_c, cache, executor=executor)
    assert evicted.added == 1
    assert evicted.evicted == 1

    # Broken and missing entries are counted separately from evicted.
    dat_b.unlink()
    c_dir = next(e['directory'] for e in read_dat_index(tmp_path / 'cache') if e['path'] == str(dat_c.absolute()))
    (tmp_path / 'cache' / c_dir / HEADER).unlink()
    dat_d = tmp_path / 'd.testdb'
    dat_d.write_bytes(_db('D', 'entry|Game D|||', 'item|d.bin|1|crc32=00000004|||'))
    cleanup = populate_cache(dat_d, cache, executor=executor)
    assert cleanup.added == 1
    assert cleanup.missing == 1
    assert cleanup.broken == 1
    assert cleanup.evicted == 0


@pytest.mark.parametrize('cached', [False, True])
@pytest.mark.parametrize('parallel', [False, True])
def test_scan_read_entries(tmp_path: Path, cached: bool, parallel: bool) -> None:
    '''Errors in the entries of a database MUST be found by the scan if asked for, with the disk cache and executors alike.'''
    dats = tmp_path / 'dats'
    dats.mkdir()
    good, damaged = dats / 'a.dat', dats / 'b.dat'
    start = '<datafile><header><name>Test</name></header><game name="game"><rom name="rom" size="1" crc="00000000"/></game>'
    good.write_text(f'{start}</datafile>')
    # The header can still be read.
    damaged.write_text(f'{start}<game name="cut">')
    cache = DiskCache(tmp_path / 'cache') if cached else None

    with ThreadPoolExecutor(1) as threads:
        executor = threads if parallel else None
        assert [database.name for database in DatabaseCollection.scan(dats, disk_cache=cache, executor=executor)] == ['Test', 'Test']
        # The second scan loads the first database from the cache.
        for _ in range(2):
            found = DatabaseCollection.scan(dats, read_entries=True, disk_cache=cache, executor=executor)
            assert [cast('FileDatabase', database).META.id for database in found] == ['frit-dat-cache-v1' if cached else 'logiqx-xml']
            assert [(error.path, type(error.error)) for error in found.errors] == [(damaged, InvalidFormat)]

        with pytest.raises(InvalidFormat):
            DatabaseCollection.scan(dats, read_entries=True, strict=True, disk_cache=cache, executor=executor)


def test_populate_cache_errors_and_zero_limit(test_format: type[FileDatabase], tmp_path: Path, executor: Executor | None) -> None:
    '''populate_cache() MUST handle load errors according to strict and reject max_entries=0.'''
    dats = tmp_path / 'dats'
    dats.mkdir()
    bad = dats / 'bad.testdb'
    bad.write_bytes(b'FRITTESTDB\nname=\xff\n')

    with pytest.raises(ValueError, match='limited to 0 entries'):
        populate_cache(dats, DiskCache(tmp_path / 'zero', max_entries=0))

    cache = DiskCache(tmp_path / 'cache')
    non_strict = populate_cache(dats, cache, strict=False, executor=executor)
    assert non_strict.added == 0
    assert len(non_strict.errors) == 1
    assert non_strict.errors[0].path == bad

    with pytest.raises(UnicodeDecodeError):
        populate_cache(dats, cache, strict=True, executor=executor)


def test_scan_cached_in_parallel(test_format: type[FileDatabase], tmp_path: Path, executor: Executor | None) -> None:
    '''Scanning with a disk cache MUST give the same databases in the same order whether or not files are parsed in parallel.'''
    root = _tree(tmp_path)
    (root / 'bad.testdb').write_bytes(b'FRITTESTDB\nname=\xff\n')
    cache = DiskCache(tmp_path / 'cache')

    for _ in range(2):
        found = DatabaseCollection.scan(root, disk_cache=cache, executor=executor)
        assert [database.name for database in found] == ['A', 'B', 'D', 'E', 'C']
        assert [error.path for error in found.errors] == [root / 'bad.testdb']
        assert isinstance(found.errors[0].error, UnicodeDecodeError)

    assert cache.stat().entries == 5

    with pytest.raises(UnicodeDecodeError):
        DatabaseCollection.scan(root, disk_cache=cache, executor=executor, strict=True)


def test_scan_releases_databases_without_gc(test_format: type[FileDatabase], tmp_path: Path, executor: Executor | None) -> None:
    '''Disk cache readers from a scan that recorded errors MUST be released with the collection, without garbage collection.'''
    import gc
    import weakref

    root = _tree(tmp_path)
    (root / 'bad.testdb').write_bytes(b'FRITTESTDB\nname=\xff\n')
    cache = DiskCache(tmp_path / 'cache')
    # Fill the cache, so that the next scan loads every database that can be cached from it.
    DatabaseCollection.scan(root, disk_cache=cache, executor=executor)
    gc.collect()
    gc.disable()

    try:
        found = DatabaseCollection.scan(root, disk_cache=cache, executor=executor)
        assert [error.path for error in found.errors] == [root / 'bad.testdb']
        # Only disk cache readers hold locks.
        readers = [weakref.ref(database) for database in found if isinstance(database, DATCache)]
        assert readers
        del found
        assert [reader() for reader in readers] == [None] * len(readers)
    finally:
        gc.enable()


def test_strict_scan_releases_databases_without_gc(test_format: type[FileDatabase], tmp_path: Path, executor: Executor | None) -> None:
    '''Disk cache readers opened by a strict scan that raises MUST be released with the error, without garbage collection.'''
    import gc

    def readers() -> int:
        return sum(isinstance(o, DATCache) for o in gc.get_objects())

    root = _tree(tmp_path)
    (root / 'bad.testdb').write_bytes(b'FRITTESTDB\nname=\xff\n')
    cache = DiskCache(tmp_path / 'cache')
    DatabaseCollection.scan(root, disk_cache=cache, executor=executor)
    gc.collect()
    before = readers()
    gc.disable()

    try:
        with pytest.raises(UnicodeDecodeError):
            DatabaseCollection.scan(root, disk_cache=cache, executor=executor, strict=True)

        assert readers() == before
    finally:
        gc.enable()


def test_store_in_parallel_without_targets(tmp_path: Path) -> None:
    '''Storing no databases in parallel MUST submit nothing and return no results.'''
    with ThreadPoolExecutor(max_workers=1) as pool:
        stored = collection._store_in_parallel([], DiskCache(tmp_path / 'cache'), (), pool, strict=False, mem_entries=None, advance=None)

    assert stored == {}


def test_scan_error_drops_tracebacks(tmp_path: Path) -> None:
    '''ScanError MUST remove the tracebacks of its error and of every exception chained to or grouped by it.'''
    def raised(error: Exception) -> Exception:
        try:
            raise error
        except Exception as exc:
            return exc

    cause = raised(OSError('cause'))
    context = raised(KeyError('context'))
    member = raised(ValueError('member'))
    group = raised(ExceptionGroup('group', [member]))
    error = raised(ValueError('error'))
    error.__cause__ = cause
    error.__context__ = context
    context.__context__ = group
    # A cycle in the chain MUST NOT make it loop.
    group.__context__ = error
    chained = (error, cause, context, group, member)
    assert all(exc.__traceback__ is not None for exc in chained)

    scan_error = ScanError(path=tmp_path / 'bad.testdb', error=error)
    assert scan_error.error is error
    assert [exc.__traceback__ for exc in chained] == [None] * len(chained)


def test_scan_submits_only_uncached(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Scanning MUST only submit the databases that are not cached yet to the executor.'''
    submitted: list[Path] = []

    class Counting(ThreadPoolExecutor):
        __slots__ = ()

        def submit[T](self: Self, fn: Callable[..., T], /, *args: object, **kwargs: object) -> Future[T]:
            submitted.append(cast('Path', args[0]))
            return super().submit(fn, *args, **kwargs)

    root = _tree(tmp_path)
    cache = DiskCache(tmp_path / 'cache')

    with Counting(max_workers=2) as pool:
        assert [database.name for database in DatabaseCollection.scan(root, disk_cache=cache, executor=pool)] == ['A', 'B', 'D', 'E', 'C']
        assert len(submitted) == 5
        submitted.clear()
        assert [database.name for database in DatabaseCollection.scan(root, disk_cache=cache, executor=pool)] == ['A', 'B', 'D', 'E', 'C']
        assert submitted == []
        (root / 'b.testdb').write_bytes(_db('B2'))
        os.utime(root / 'b.testdb', ns=(0, 1))
        assert [database.name for database in DatabaseCollection.scan(root, disk_cache=cache, executor=pool)] == ['A', 'B2', 'D', 'E', 'C']
        assert submitted == [root / 'b.testdb']


@pytest.mark.parametrize('processes', (False, True))
def test_scan_parallel_over_cache_capacity(
    processes: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Over-capacity scans MUST use one full prune and keep every returned database readable.'''
    root = tmp_path / 'dats'
    root.mkdir()
    paths = [root / f'{number}.dat' for number in range(5)]
    for number, path in enumerate(paths):
        dat = _xml(f'Database {number}').replace(
            '</datafile>', f'<game name="Game {number}"><rom name="file.bin" size="1"/></game></datafile>',
        )
        path.write_text(dat, encoding='utf-8')

    cache = DiskCache(tmp_path / 'cache', max_entries=2)
    cache.load(paths[0], LogiqxDAT)
    prune_calls: list[int] = []
    puts: list[tuple[Path, bool, bool]] = []
    progress: list[tuple[int, int]] = []
    original_prune, original_put = DiskCache.prune, DiskCache.put

    def prune(instance: DiskCache, required: int = 0) -> PruneResult:
        prune_calls.append(required)
        return original_prune(instance, required)

    def put(instance: DiskCache, database: FileDatabase, /, *, verify: bool = True, used: bool = False) -> StoreResult:
        puts.append((database.path, verify, used))
        return original_put(instance, database, verify=verify, used=used)

    def unexpected_load(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError('A worker result should already be available through its cache reader')

    monkeypatch.setattr(DiskCache, 'prune', prune)
    monkeypatch.setattr(DiskCache, 'put', put)
    monkeypatch.setattr(DiskCache, 'load', unexpected_load)
    pool = ProcessPoolExecutor(max_workers=2, mp_context=get_context('spawn')) if processes else ThreadPoolExecutor(max_workers=2)
    with pool:
        found = DatabaseCollection.scan(
            root, disk_cache=cache, executor=pool, progress=lambda complete, total: progress.append((complete, total)),
        )

    assert prune_calls == [0]
    if not processes:
        assert sorted(puts) == [(path, False, True) for path in paths[1:]]
    assert progress == [(number, 5) for number in range(6)]
    assert found.errors == ()
    assert all(isinstance(database, DATCache) for database in found)
    assert [database.name for database in found] == [f'Database {number}' for number in range(5)]
    assert cache.stat().entries == 2
    assert [database[0].name for database in found] == [f'Game {number}' for number in range(5)]


def test_scan_parallel_prune_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''A cache prune failure MUST be logged and leave the scan usable.'''
    source = tmp_path / 'source.dat'
    source.write_text(_xml('Source'), encoding='utf-8')
    cache = DiskCache(tmp_path / 'cache')

    def fail(*args: object, **kwargs: object) -> NoReturn:
        raise OSError('prune failed')

    monkeypatch.setattr(DiskCache, 'prune', fail)
    with ThreadPoolExecutor(max_workers=2) as pool:
        found = DatabaseCollection.scan(source, disk_cache=cache, executor=pool, strict=True)
    assert [database.name for database in found] == ['Source']
    assert cache.stat().entries == 1
    assert 'Could not prune the DAT cache' in caplog.text


def test_scan_reuses_builtin_detection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Warm scans MUST reuse unchanged probes but still find replaced and added files.'''
    root = tmp_path / 'dats'
    root.mkdir()
    plain, archive = root / 'a.dat', root / 'b.zip'

    def xml(name: str) -> str:
        return f'<?xml version="1.0"?>\n<datafile><header><name>{name}</name></header></datafile>'

    plain.write_text(xml('Plain'))
    with ZipFile(archive, 'w') as output:
        output.writestr('nested/b.dat', xml('Archive'))
    cache_path = tmp_path / 'cache'
    assert [db.name for db in DatabaseCollection.scan(root, disk_cache=DiskCache(cache_path))] == ['Plain', 'Archive']

    original = collection._detect
    probed: list[Path] = []

    def detect(
        path: Path, skip: Collection[str], options: Mapping[str, object],
    ) -> tuple[tuple[str, type[FileDatabase]], ...]:
        probed.append(path)
        return original(path, skip, options)

    monkeypatch.setattr(collection, '_detect', detect)

    def unexpected_executor() -> NoReturn:
        raise AssertionError('A fully cached scan does not need an executor')

    assert [db.name for db in DatabaseCollection.scan(
        root, disk_cache=DiskCache(cache_path), executor_factory=unexpected_executor,
    )] == ['Plain', 'Archive']
    assert probed == []

    added = root / 'c.dat'
    added.write_text(xml('Added'))
    with ZipFile(archive, 'w') as output:
        output.writestr('nested/new.dat', xml('Replacement'))
    os.utime(archive, ns=(0, 1))
    assert [db.name for db in DatabaseCollection.scan(root, disk_cache=DiskCache(cache_path))] == ['Plain', 'Replacement', 'Added']
    assert probed == [archive, added]

    probed.clear()
    assert not DatabaseCollection.scan(root, disk_cache=DiskCache(cache_path), skip_formats=('logiqx-xml',))
    assert probed == [plain, archive, added]



def _xml(name: str) -> str:
    return f'<?xml version="1.0"?>\n<datafile><header><name>{name}</name></header></datafile>'


@pytest.fixture
def probed(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    '''Record the files that format detection runs on.'''
    original = collection._detect
    files: list[Path] = []
    lock = threading.Lock()

    def detect(path: Path, skip: Collection[str], options: Mapping[str, object]) -> tuple[tuple[str, type[FileDatabase]], ...]:
        with lock:
            files.append(path)
        return original(path, skip, options)

    monkeypatch.setattr(collection, '_detect', detect)
    return files


def test_detection_reused_across_scans(tmp_path: Path, probed: list[Path]) -> None:
    '''Recorded formats MUST be reused for unchanged files by any scan, including scans of a single file.'''
    root = tmp_path / 'dats'
    (root / 'sub').mkdir(parents=True)
    plain, nested = root / 'a.dat', root / 'sub' / 'b.dat'
    plain.write_text(_xml('Plain'))
    nested.write_text(_xml('Nested'))
    cache = DiskCache(tmp_path / 'cache')

    assert [db.name for db in DatabaseCollection.scan(root / 'sub', disk_cache=cache)] == ['Nested']
    assert [db.name for db in DatabaseCollection.scan(plain, disk_cache=cache)] == ['Plain']
    assert sorted(probed) == [plain, nested]

    probed.clear()
    assert [db.name for db in DatabaseCollection.scan(root, disk_cache=cache)] == ['Plain', 'Nested']
    assert [db.name for db in DatabaseCollection.scan(nested, disk_cache=cache)] == ['Nested']
    assert probed == []

    # A file whose size changed is checked again, even if its modification time is the same.
    stat = plain.stat()
    plain.write_text(_xml('Plain, longer'))
    os.utime(plain, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    DatabaseCollection.scan(root, disk_cache=cache)
    assert probed == [plain]

    rows = query_dat_index(tmp_path / 'cache', 'SELECT source, found FROM detection')
    assert sorted(rows) == sorted((os.fsencode(path.absolute()), '[["","logiqx-xml"]]') for path in (plain, nested))


def test_detection_reused_by_populate(tmp_path: Path, probed: list[Path], executor: Executor | None) -> None:
    '''populate_cache() MUST record the formats it finds, and reuse them for unchanged files.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'a.dat').write_text(_xml('A'))
    with ZipFile(root / 'b.zip', 'w') as output:
        output.writestr('x/b.dat', _xml('B'))
        output.writestr('c.dat', _xml('C'))
    cache = DiskCache(tmp_path / 'cache')

    assert populate_cache(root, cache, executor=executor).added == 3
    assert sorted(probed) == [root / 'a.dat', root / 'b.zip']

    probed.clear()
    assert populate_cache(root, cache, executor=executor).added == 0
    assert sorted(db.name for db in DatabaseCollection.scan(root, disk_cache=cache, executor=executor)) == ['A', 'B', 'C']
    assert probed == []


def test_detection_kept_only_for_cached_files(tmp_path: Path, probed: list[Path]) -> None:
    '''Formats MUST only be recorded for files with databases in the cache.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'a.dat').write_text(_xml('A'))
    (root / 'b.dat').write_text(_xml('B'))
    write_cache(DatabaseCollection.scan(root / 'a.dat')[0], tmp_path / 'parsed')
    require_symlinks(tmp_path)
    (root / HEADER).symlink_to(tmp_path / 'parsed' / HEADER)
    cache = DiskCache(tmp_path / 'cache', max_entries=1)

    DatabaseCollection.scan(root, disk_cache=cache)
    probed.clear()
    DatabaseCollection.scan(root, disk_cache=cache)
    # One of the two XML DATs is not kept in the cache, nor is the frit DAT cache, so their formats are checked again.
    assert len(probed) == 2 and root / HEADER in probed


@pytest.mark.parametrize('found', ([['../x.dat', 'logiqx-xml']], [['', 'no-such-format']], []))
def test_invalid_detection_ignored(tmp_path: Path, probed: list[Path], found: list[list[str]]) -> None:
    '''Recorded formats that are unsafe, unknown, or empty MUST NOT be used.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'a.dat').write_text(_xml('A'))
    cache = DiskCache(tmp_path / 'cache')
    DatabaseCollection.scan(root, disk_cache=cache)

    query_dat_index(tmp_path / 'cache', 'UPDATE detection SET found = ?', json.dumps(found))
    probed.clear()
    assert [db.name for db in DatabaseCollection.scan(root, disk_cache=cache)] == ['A']
    assert probed == [root / 'a.dat']


def test_detection_record_failures(tmp_path: Path, probed: list[Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Failures to read or record formats MUST only make files be checked again.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'a.dat').write_text(_xml('A'))
    cache = DiskCache(tmp_path / 'cache')

    def fail(*args: object) -> NoReturn:
        raise OSError('unreadable')

    with monkeypatch.context() as patch:
        patch.setattr(DiskCache, '_record_detections', fail)
        assert [db.name for db in DatabaseCollection.scan(root, disk_cache=cache)] == ['A']

    DatabaseCollection.scan(root, disk_cache=cache)
    probed.clear()
    monkeypatch.setattr(DiskCache, '_detection', fail)
    assert [db.name for db in DatabaseCollection.scan(root, disk_cache=cache)] == ['A']
    assert probed == [root / 'a.dat']


def test_detection_without_cache_directory(tmp_path: Path) -> None:
    '''Reading or recording formats MUST NOT create a missing cache directory.'''
    cache = DiskCache(tmp_path / 'cache')
    assert cache._detection('key', str(tmp_path / 'a.dat')) is None
    cache._record_detections('key', {str(tmp_path / 'a.dat'): [[0, 0, 0], [['', 'logiqx-xml']]]})
    assert not (tmp_path / 'cache').exists()


@pytest.mark.parametrize(('column', 'value'), (
    ('found', '{'), ('found', '1'), ('found', '[["a"]]'), ('found', '[["a", 1]]'), ('state', '{'), ('state', '[1, 2]'),
    ('state', '[1, 2, 3.5]'), ('state', b'\xff'), ('key', 'other'),
))
def test_invalid_detection_row(tmp_path: Path, probed: list[Path], column: str, value: str | bytes) -> None:
    '''Malformed detection results, and those with another key, MUST be ignored and replaced, and MUST NOT affect the entries.'''
    path = tmp_path / 'a.dat'
    path.write_text(_xml('A'))
    cache = DiskCache(tmp_path / 'cache')
    DatabaseCollection.scan(path, disk_cache=cache)
    rows = query_dat_index(cache.directory, 'SELECT * FROM detection')
    query_dat_index(cache.directory, f'UPDATE detection SET {column} = ?', value)
    probed.clear()

    for _ in range(2):
        assert isinstance(DatabaseCollection.scan(path, disk_cache=cache)[0], DATCache)
        assert probed == [path]
        assert query_dat_index(cache.directory, 'SELECT * FROM detection') == rows


def test_detection_deleted_with_last_entry(tmp_path: Path) -> None:
    '''The formats of a file MUST be deleted together with the last entry for a database in it.'''
    archive, other = tmp_path / 'a.zip', tmp_path / 'b.dat'
    other.write_text(_xml('Other'))

    with ZipFile(archive, 'w') as output:
        output.writestr('a.dat', _xml('A'))
        output.writestr('b.dat', _xml('B'))

    cache = DiskCache(tmp_path / 'cache')

    for path in (archive, other):
        DatabaseCollection.scan(path, disk_cache=cache)

    def sources() -> set[bytes]:
        return {source for source, in query_dat_index(cache.directory, 'SELECT source FROM detection')}

    directories = {entry['path']: cache.directory / entry['directory'] for entry in read_dat_index(cache.directory)}
    assert sources() == {os.fsencode(archive), os.fsencode(other)}
    (directories[str(archive / 'a.dat')] / HEADER).unlink()
    assert cache.prune().removed == 1
    assert sources() == {os.fsencode(archive), os.fsencode(other)}
    # Storing a database again keeps the result of its file.
    cache.store(LogiqxDAT(other))
    assert sources() == {os.fsencode(archive), os.fsencode(other)}
    (directories[str(archive / 'b.dat')] / HEADER).unlink()
    assert cache.prune().removed == 1
    assert sources() == {os.fsencode(other)}


def test_detections_written_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Recording formats MUST only write those that changed, and none for files without an entry.'''
    paths = [tmp_path / f'{name}.dat' for name in 'abc']
    cache = DiskCache(tmp_path / 'cache')

    for path in paths[:2]:
        path.write_text(_xml(path.stem))
        cache.store(LogiqxDAT(path))

    written: list[str] = []
    record = _Index.record_detection

    def recording(self: _Index, source: str, values: tuple[str, str, str]) -> None:
        written.append(source)
        record(self, source, values)

    monkeypatch.setattr(_Index, 'record_detection', recording)
    results: dict[str, list[object]] = {str(path): [[1, 2, 3], [['', 'logiqx-xml']]] for path in paths}

    for _ in range(2):
        cache._record_detections('key', results)
        assert written == [str(path) for path in paths[:2]]

    results[str(paths[1])] = [[1, 2, 4], [['', 'logiqx-xml']]]
    written.clear()
    cache._record_detections('key', results)
    assert written == [str(paths[1])]
    assert [cache._detection('key', str(path)) for path in paths] == [results[str(paths[0])], results[str(paths[1])], None]
    assert cache._detection('other', str(paths[0])) is None


def test_scan_executor_ignored(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''The executor MUST NOT be used without a disk cache that may hold entries.'''
    class _Unused(ThreadPoolExecutor):
        __slots__ = ()

        def submit(self: _Unused, *args: object, **kwargs: object) -> NoReturn:
            raise AssertionError('The executor MUST NOT be used')

    root = _tree(tmp_path)

    with _Unused() as pool:
        for cache in (None, DiskCache(tmp_path / 'zero', max_entries=0)):
            assert [database.name for database in DatabaseCollection.scan(root, disk_cache=cache, executor=pool)] == ['A', 'B', 'D', 'E', 'C']


def test_store_errors(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, executor: Executor | None) -> None:
    '''Errors storing a database MUST be raised by populate_cache(), and MUST only be logged when scanning.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'a.testdb').write_bytes(_db('A'))
    cache = DiskCache(tmp_path / 'cache')

    def fail(_self: DiskCache, _database: FileDatabase, **_kwargs: object) -> NoReturn:
        raise OSError('disk full')

    monkeypatch.setattr(DiskCache, 'put', fail)
    monkeypatch.setattr(DiskCache, 'store', fail)

    with pytest.raises(OSError, match='disk full'):
        populate_cache(root, cache, executor=executor)

    assert [database.name for database in DatabaseCollection.scan(root, disk_cache=cache, executor=executor)] == ['A']


def test_detection_errors_cached(
    test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, executor: Executor | None,
) -> None:
    '''Files that cannot be checked for databases MUST be skipped when caching them.'''
    root = _tree(tmp_path)

    def broken(*args: object) -> None:
        raise FRITException('broken')

    monkeypatch.setattr(collection, '_detect', broken)
    assert populate_cache(root, DiskCache(tmp_path / 'cache'), executor=executor).added == 0
    assert len(DatabaseCollection.scan(root, disk_cache=DiskCache(tmp_path / 'cache'), executor=executor)) == 0


@pytest.mark.parametrize('populate', (False, True))
def test_over_limit_warning(
    test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    executor: Executor | None, populate: bool,
) -> None:
    '''Directories with more cacheable DATs than the disk cache keeps MUST be warned about, once for each directory and cache.'''
    import logging

    caplog.set_level(logging.WARNING, 'frit.core.dat.collection')
    monkeypatch.setattr(collection, '_WARNED', set())
    root = _tree(tmp_path)
    (root / 'bad.testdb').write_bytes(b'FRITTESTDB\nname=\xff\n')

    def run(path: Path, max_entries: int) -> None:
        cache = DiskCache(tmp_path / f'cache-{max_entries}', max_entries=max_entries)

        if populate:
            populate_cache(path, cache, executor=executor)
        else:
            DatabaseCollection.scan(path, disk_cache=cache, executor=executor)

    def warnings() -> list[str]:
        return [r.getMessage() for r in caplog.records if 'cannot all stay cached' in r.getMessage()]

    real_source_file = collection.source_file
    monkeypatch.setattr(collection, 'source_file', lambda target: None if target.name == 'b.testdb' else real_source_file(target))

    # Four DATs can be cached: the broken one does not count, nor does B, which is treated as not being on the filesystem, nor
    # does a single archive holding two.
    run(root, 4)
    run(root / 'pack.zip', 1)
    assert warnings() == []

    run(root, 3)
    run(root, 3)
    assert warnings() == [
        f'{root} holds 4 DAT files, more than the 3 that the DAT cache in {tmp_path / "cache-3"} keeps, so they cannot all stay '
        'cached and some are parsed again each time they are used',
    ]

    run(root, 2)
    assert len(warnings()) == 2


@pytest.mark.parametrize(('name', 'safe'), (
    ('', True), ('a', True), ('a/b', True), ('./a', True), ('a:b/c', False), ('.', False), ('..', False), ('a/../b', False), ('a\\..\\b', False),
    ('/a', False), ('\\a', False), ('C:a', False), ('//host/share', False), ('a\0b', False), ('ab:c', True),
))
def test_safe_member(name: str, safe: bool) -> None:
    '''Paths that leave their directory on any platform MUST be rejected on every platform.'''
    assert safe_member(name) is safe
