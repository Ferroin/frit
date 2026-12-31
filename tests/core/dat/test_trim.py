# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for matching trimmed ROMs against ROM databases by the data they have once their padding is restored.

   Each rule is tested with databases held in memory and with cached ones, which use separate code to look up candidates.'''

import hashlib
import logging
import re

from typing import TYPE_CHECKING, Final, Self
from zlib import crc32

import pytest

from frit.core.dat.base import MemoryDatabase, ROMDatabase
from frit.core.dat.collection import DatabaseCollection
from frit.core.dat.filter import EntryFilter
from frit.core.dat.formats import frit_cache
from frit.core.dat.formats.frit_cache import DATCache, write_cache
from frit.core.dat.match import MatchKind, MatchSubject
from frit.core.dat.types import FILE_HASHES, DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind
from frit.core.rom.base import FileSizeConstraint, ROMMedia, ROMViewRole, ViewDerivation
from frit.core.rom.flat import FlatROM
from frit.core.rom.hash import LibRetroCRC, RAFullMD5
from frit.core.rom.trim import PaddedPart, Padding, TrimRules
lazy from frit.core.dat.assembly import GameAssembler, match_records
lazy from frit.core.dat.retroachievements.api import Console
lazy from frit.core.dat.retroachievements.cache import RetroAchievementsCache
lazy from frit.core.dat.retroachievements.database import RetroAchievementsCached
lazy from tests.core.dat.retroachievements.helpers import seed_cache

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.core.dat.match import DatabaseMatch

    type MakeDatabase = Callable[..., ROMDatabase]

STORED: Final = b'The used data of a cartridge'
SIZES: Final = (32, 64, 128)


class _Trimmed(
    FlatROM,
    name='Format with trimming rules',
    id='test-trimmed',
    file_extensions=frozenset({'.bin'}),
    platform='Test',
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    file_size=FileSizeConstraint(maximum=256),
    trimming=TrimRules(sizes=SIZES),
):
    __slots__ = ()


def full(size: int = 64, byte: int = 0xff, data: bytes = STORED) -> bytes:
    return data.ljust(size, bytes((byte,)))


def item(
    data: bytes, *names: str, name: str = 'full.bin', size: int | None = -1, kind: ItemKind = ItemKind.ROM, other: dict[str, str] | None = None,
) -> EntryItem:
    '''Return a file with the given hashes of some data, by default CRC32 and SHA-1. Other hashes replace the right ones.'''
    known = {
        'crc32': f'{crc32(data):08x}',
        'md5': hashlib.md5(data, usedforsecurity=False).hexdigest(),
        'sha1': hashlib.sha1(data, usedforsecurity=False).hexdigest(),
    }
    hashes = {key: known[key] for key in names or ('crc32', 'sha1')} | (other or {})
    return EntryItem(name=name, size=len(data) if size == -1 else size, hashes=frozendict(hashes), kind=kind)


def entry(name: str, *items: EntryItem) -> DatabaseEntry:
    return DatabaseEntry(name=name, items=items)


@pytest.fixture(params=('memory', 'cached'))
def make(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MakeDatabase:
    '''Provide a factory for databases with the given entries. Cached ones have two entries in each chunk.'''
    monkeypatch.setattr(frit_cache, 'CHUNK_SIZE', 2)
    count = 0

    def factory(*entries: DatabaseEntry) -> ROMDatabase:
        nonlocal count
        count += 1
        database = MemoryDatabase(entries, name=f'DAT {count}')
        return database if request.param == 'memory' else DATCache(write_cache(database, tmp_path / f'cache-{count}'))

    return factory


@pytest.fixture
def rom(tmp_path: Path) -> _Trimmed:
    return load(tmp_path)


def load(tmp_path: Path, data: bytes = STORED, name: str = 'game.bin') -> _Trimmed:
    path = tmp_path / name
    path.write_bytes(data)
    return _Trimmed(path)


def match(
    rom: FlatROM, *databases: ROMDatabase, minimum: MatchKind = MatchKind.IDENTIFIER, hashes: tuple[str, ...] = FILE_HASHES,
) -> tuple[DatabaseMatch, ...]:
    '''Match a ROM on its own and in a batch, which MUST have the same result.'''
    collection = DatabaseCollection(databases)
    alone = collection.match_subject(MatchSubject(rom, hashes), minimum=minimum)
    subject = MatchSubject(rom, hashes)
    batch = collection.match_subjects((subject, subject), minimum=minimum)
    assert [summary(alone)] * 2 == [summary(result) for result in batch]
    return alone


def summary(matches: tuple[DatabaseMatch, ...]) -> list[tuple[object, ...]]:
    return [
        (found.database.name, found.entry.name, found.kind, found.identifiers, tuple(i.view and i.view.padding for i in found.items))
        for found in matches
    ]


@pytest.mark.parametrize('size', SIZES)
@pytest.mark.parametrize('byte', (0x00, 0xff))
def test_restored(size: int, byte: int, make: MakeDatabase, rom: _Trimmed) -> None:
    '''A ROM MUST match the full dump of any known size, whichever byte pads it, with the data of the restored padding.'''
    other = entry('Other', item(b'Another game'))
    found, = match(rom, make(other, other, entry('Game', item(full(size, byte)))))
    matched, = found.items

    assert (found.entry.name, found.index, found.kind, found.weak, found.missing) == ('Game', 2, MatchKind.DERIVED, False, ())
    assert matched.matched == {'crc32', 'sha1'}
    assert matched.view is not None
    assert (matched.view.role, matched.view.path) == (ROMViewRole.DERIVED, None)
    assert matched.view.derivations == {ViewDerivation.PADDING_RESTORED}
    assert matched.view.padding == Padding(size=size, byte=byte)
    assert isinstance(matched.view.view.data, PaddedPart)
    assert matched.view.info == {
        'name': 'game.bin', 'role': ROMViewRole.DERIVED, 'derivations': (ViewDerivation.PADDING_RESTORED,),
        'part': f'untrimmed-{size}-{byte:02x}', 'size': size, 'stored_size': len(STORED), 'full_size': size, 'padding_byte': byte,
    }


def test_cut_into_padding(make: MakeDatabase, tmp_path: Path) -> None:
    '''A ROM that still has some of its padding MUST match as well.'''
    assert [found.kind for found in match(load(tmp_path, full(40)), make(entry('Game', item(full(128)))))] == [MatchKind.DERIVED]


@pytest.mark.parametrize('data', (full(64)[:-1] + b'x', full(48), full(256), STORED[:-1] + b'\x00' + b'\xff' * 36))
def test_other_data(data: bytes, make: MakeDatabase, rom: _Trimmed) -> None:
    '''A ROM MUST NOT match data that is not all of its own, of a size that is not known, or that has more than one padding byte.'''
    assert match(rom, make(entry('Game', item(data)))) == ()


def test_full_dump(make: MakeDatabase, tmp_path: Path) -> None:
    '''A ROM that matches by the data it has MUST NOT be compared with larger dumps, even if they would match.'''
    database = make(entry('Small', item(full(32))), entry('Large', item(full(64))))
    assert [(found.entry.name, found.kind) for found in match(load(tmp_path, full(32)), database)] == [('Small', MatchKind.EXACT)]


def test_data_match_below_minimum(make: MakeDatabase, tmp_path: Path) -> None:
    '''A match by data that is weaker than asked for MUST also prevent the search.'''
    database = make(entry('Set', item(full(32)), item(b'other')), entry('Large', item(full(64))))
    assert match(load(tmp_path, full(32)), database, minimum=MatchKind.DERIVED) == ()


def test_data_match_filtered(make: MakeDatabase, tmp_path: Path) -> None:
    '''A match by data that the filter rejects MUST also prevent the search, and the filter MUST apply to its results.'''
    database = make(entry('Small', item(full(32))), entry('Large', item(full(64))))
    collection = DatabaseCollection((database,), entry_filter=EntryFilter(include=(re.compile('Large'),)))
    result = collection.match_subject_filtered(MatchSubject(load(tmp_path, full(32))))
    assert (result.matches, [found.entry.name for found in result.filtered]) == ((), ['Small'])

    collection = collection.with_filter(EntryFilter(include=(re.compile('Small'),)))
    result = collection.match_subject_filtered(MatchSubject(load(tmp_path, full(33), 'other.bin')))
    assert (result.matches, [found.entry.name for found in result.filtered]) == ((), ['Large'])


def test_each_database(make: MakeDatabase, rom: _Trimmed) -> None:
    '''The search MUST be decided for each database on its own.'''
    stored, restored, neither = make(entry('Trimmed', item(STORED))), make(entry('Full', item(full()))), make(entry('Other', item(b'other')))
    assert [(found.entry.name, found.kind) for found in match(rom, neither, restored, stored)] == [
        ('Trimmed', MatchKind.EXACT), ('Full', MatchKind.DERIVED),
    ]


def test_combined_with_name(make: MakeDatabase, rom: _Trimmed) -> None:
    '''A match by name MUST NOT prevent the search, and its entry MUST NOT be listed twice.'''
    database = make(entry('Other', item(b'other', name='game.bin')), entry('game', item(full())))
    assert [(found.entry.name, found.kind) for found in match(rom, database, minimum=MatchKind.NAME)] == [
        ('game', MatchKind.DERIVED), ('Other', MatchKind.NAME),
    ]


def test_combined_with_identifier(make: MakeDatabase, rom: _Trimmed) -> None:
    '''A match by data MUST keep the identifiers that also matched its entry.'''
    identifier = {'retroachievements_hash': hashlib.md5(STORED, usedforsecurity=False).hexdigest()}
    found, = match(rom, make(entry('Game', item(full(), other=identifier))))
    assert (found.kind, found.identifiers) == (MatchKind.DERIVED, {'retroachievements_hash'})
    assert [(i.matched, i.view is None) for i in found.items] == [({'crc32', 'sha1'}, False), ({'retroachievements_hash'}, True)]


def test_minimum(make: MakeDatabase, rom: _Trimmed) -> None:
    '''Matches weaker than asked for MUST be left out, and an exact match MUST NOT start the search.'''
    database = make(entry('Set', item(full()), item(b'other')), entry('Game', item(full())))
    names = {minimum: [found.entry.name for found in match(rom, database, minimum=minimum)] for minimum in MatchKind}
    assert names[MatchKind.PARTIAL] == ['Game', 'Set']
    assert names[MatchKind.DERIVED] == ['Game']
    assert names[MatchKind.EXACT] == []


@pytest.mark.parametrize('recorded, hashes, found', (
    (('crc32', 'sha1'), ('crc32', 'sha1'), True),
    (('crc32', 'sha1'), ('sha1',), True),        # CRC32 is used to look for the file, but was not selected.
    (('crc32', 'sha1'), ('crc32',), False),
    (('crc32',), ('crc32', 'sha1'), False),
    (('sha1',), ('crc32', 'sha1'), True),
    (('sha1',), ('sha1',), True),
    (('sha1',), ('md5',), False),
    (('crc32', 'md5'), ('sha1',), False),
    (('crc32', 'sha1'), (), False),
))
def test_hashes(recorded: tuple[str, ...], hashes: tuple[str, ...], found: bool, make: MakeDatabase, rom: _Trimmed) -> None:
    '''A strong hash that is both recorded and selected MUST be needed, and CRC32s MUST NOT be.'''
    matches = match(rom, make(entry('Game', item(full(), *recorded))), hashes=hashes)
    assert [i.matched for m in matches for i in m.items] == ([frozenset(recorded).intersection(hashes)] if found else [])


def test_crc32_alone(make: MakeDatabase, rom: _Trimmed) -> None:
    '''A file with the same CRC32 but another strong hash, or none, MUST NOT match.'''
    assert match(rom, make(
        entry('Wrong', item(full(), other={'sha1': '00' * 20})), entry('None', item(full(), 'crc32')), entry('Other', item(b'other')),
    )) == ()


def test_some_crc32s(make: MakeDatabase, rom: _Trimmed) -> None:
    '''A file without a CRC32 MUST be found in a database that has them for other files.'''
    database = make(*(entry(f'Other {i}', item(bytes((i,)) * 64)) for i in range(5)), entry('Game', item(full(), 'sha1')))
    assert [found.entry.name for found in match(rom, database)] == ['Game']


def test_unknown_size(make: MakeDatabase, rom: _Trimmed) -> None:
    '''A file whose size is not recorded MUST NOT match, also if another file has the size.'''
    assert match(rom, make(entry('Game', item(full(), size=None)), entry('Other', item(b'x' * 64)))) == ()


def test_disk(make: MakeDatabase, rom: _Trimmed) -> None:
    '''Disks MUST NOT match, or count as files without a CRC32.'''
    assert match(rom, make(entry('Disk', item(full(), 'sha1', kind=ItemKind.DISK)), entry('Other', item(b'x' * 64)))) == ()


class _Reads:
    '''Records the names of the parts of ROMs that are hashed.'''
    __slots__ = ('parts',)

    def __init__(self: Self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.parts: list[str | None] = []
        from frit.core.rom.hash import Hashes
        original = Hashes.match_digests

        def match_digests(hashes: Hashes, view: object, names: tuple[str, ...], /) -> object:
            self.parts.append(getattr(view, 'part'))
            return original(hashes, view, names)  # type: ignore[arg-type]

        monkeypatch.setattr(Hashes, 'match_digests', match_digests)


@pytest.mark.parametrize('items, parts', (
    ((item(b'other'),), []),                                                             # No size is recorded, so nothing is read.
    ((item(b'x' * 64),), ['raw']),                                                       # No CRC32 is recorded, so nothing is built.
    ((item(full()),), ['raw', 'untrimmed-64-ff']),
    ((item(b'x' * 64, 'sha1'),), ['untrimmed-64-00', 'untrimmed-64-ff']),                # There are no CRC32s, so none is calculated.
    ((item(b'x' * 64, 'sha1'), item(b'x' * 32)), ['raw', 'untrimmed-64-00', 'untrimmed-64-ff']),
    ((item(b'x' * 64, 'crc32'),), []),                                                   # Nothing can prove a match.
))
def test_work(items: tuple[EntryItem, ...], parts: list[str], make: MakeDatabase, rom: _Trimmed, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Only the data of candidates that the database can have MUST be hashed, and only once for several databases.'''
    reads = _Reads(monkeypatch)
    DatabaseCollection((make(entry('Game', *items)), make(entry('Game', *items)))).match_subject(MatchSubject(rom))
    assert reads.parts == parts


def test_patched(make: MakeDatabase, tmp_path: Path) -> None:
    '''A ROM with patches applied MUST NOT be treated as trimmed.'''
    (tmp_path / 'game.ips').write_bytes(b'PATCH' + b'\x00\x00\x00' + b'\x00\x01' + b'X' + b'EOF')
    path = load(tmp_path).path
    patched = _Trimmed(path, autopatch=True)
    assert len(patched.patches) == 1
    assert match(patched, make(entry('Game', item(full(data=b'X' + STORED[1:]))), entry('Original', item(full())))) == ()


@pytest.mark.parametrize('method', ('padding_candidates', 'untrimmed_view'))
def test_unreadable(
    method: str, make: MakeDatabase, rom: _Trimmed, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    '''An error from reading the ROM during the search MUST be logged once, and MUST NOT affect the other matches.'''
    def fail(*args: object) -> None:
        raise OSError('broken')

    databases = tuple(make(entry('game', item(full()))) for _ in range(3))
    monkeypatch.setattr(_Trimmed, method, fail)
    subject = MatchSubject(rom)

    with caplog.at_level(logging.WARNING):
        for _ in range(2):
            found = DatabaseCollection(databases).match_subject(subject, minimum=MatchKind.NAME)
            assert [m.kind for m in found] == [MatchKind.NAME] * 3

    assert [record.getMessage() for record in caplog.records] == [f'Could not check whether {rom.path} is trimmed: broken']
    assert subject.candidates == ()
    assert subject.candidate_crc32(Padding(size=64, byte=0xff)) is None
    assert subject.with_candidates((Padding(size=64, byte=0xff),)).views == ()


def test_unreadable_crc32(rom: _Trimmed, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''An error from calculating the CRC32 of the ROM MUST be logged, after which it has no candidates.'''
    def fail(*args: object) -> None:
        raise ValueError('broken')

    subject = MatchSubject(rom)
    monkeypatch.setattr(type(rom.hashes), 'match_digests', fail)
    assert subject.candidate_crc32(subject.candidates[0]) is None
    assert (subject.candidates, len(caplog.records)) == ((), 1)


def test_readable(rom: _Trimmed, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The subject for the readable views MUST have candidates only if the data that lacks the padding can be read.'''
    readable, errors = MatchSubject(rom).readable()
    assert (len(readable.candidates), errors) == (6, ())

    subject = MatchSubject(rom)

    def fail(*args: object) -> None:
        raise ValueError('broken')

    monkeypatch.setattr(type(rom.hashes), 'match_digests', fail)
    readable, errors = subject.readable()
    assert (readable.candidates, len(errors)) == ((), 1)


def test_candidate_subject(rom: _Trimmed) -> None:
    '''A subject for candidates MUST only have the views of their data, share them, and have no identifiers.'''
    subject = MatchSubject(rom)
    padding = Padding(size=128, byte=0)
    restored = subject.with_candidates((padding,))
    assert [view.padding for view in restored.views] == [padding]
    assert restored.views[0] is subject.with_candidates((padding,)).views[0]
    assert (restored.identifier('libretro_crc'), restored.serial) == (None, None)
    assert subject.candidate_crc32(padding) == f'{crc32(full(128, 0)):08x}'
    assert [view.padding for view in subject.views] == [None]


def test_single_database(make: MakeDatabase, rom: _Trimmed) -> None:
    '''Matching against a single database MUST NOT include the search.'''
    assert make(entry('Game', item(full()))).match_subject(MatchSubject(rom)) == ()


def test_disk_cache(tmp_path: Path, rom: _Trimmed, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A cache that is locked against changes MUST only be opened if it can have the size of a candidate.'''
    def database(name: str, size: int) -> DATCache:
        ret = DATCache(write_cache(MemoryDatabase((entry('Game', item(full(size))),)), tmp_path / name))
        ret._retain_index(lambda: None)
        return ret

    collections = {size: DatabaseCollection((database(f'cache-{size}', size),)) for size in (48, 64)}
    subject = MatchSubject(rom)
    opened: list[DATCache] = []
    original = DATCache._open_index

    def open_index(cache: DATCache) -> object:
        opened.append(cache)
        return original(cache)

    monkeypatch.setattr(DATCache, '_open_index', open_index)
    assert collections[48].match_subject(subject, minimum=MatchKind.PARTIAL) == ()
    assert opened == []
    assert [found.kind for found in collections[64].match_subject(subject, minimum=MatchKind.PARTIAL)] == [MatchKind.DERIVED]
    assert len(opened) == 1


def test_sizes_found_once(tmp_path: Path, rom: _Trimmed, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The sizes of files without a CRC32 MUST be found once for each cached database, without keeping the chunks read for it.'''
    monkeypatch.setattr(frit_cache, 'CHUNK_SIZE', 1)
    entries = (*(entry(f'Other {i}', item(bytes((i,)) * 64, 'sha1')) for i in range(4)), entry('CRC32', item(b'other')))
    cache = DATCache(write_cache(MemoryDatabase(entries), tmp_path / 'cache'))
    read: list[int] = []
    original = getattr(DATCache, '_DATCache__load_chunk')

    def load_chunk(self: DATCache, number: int, *args: object) -> object:
        read.append(number)
        return original(self, number, *args)

    monkeypatch.setattr(DATCache, '_DATCache__load_chunk', load_chunk)
    cache[2]
    read.clear()

    for _ in range(2):
        assert DatabaseCollection((cache,)).match_subject(MatchSubject(rom)) == ()

    assert read == [0, 1, 3]


def test_only_entries(rom: _Trimmed) -> None:
    '''A database class, such as that of a plugin, MUST NOT need any code of its own for the search.'''
    class Entries(ROMDatabase):
        __slots__ = ()
        metadata = DatabaseMetadata(name='Entries')
        _fallback_name = 'Entries'
        _entries = (entry('Game', item(full())),)

    assert [(found.entry.name, found.kind) for found in match(rom, Entries())] == [('Game', MatchKind.DERIVED)]


def test_retroachievements(tmp_path: Path, rom: _Trimmed, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The games of a RetroAchievements database MUST NOT be read for the search, as it has no hashes that can prove a match.'''
    database = RetroAchievementsCached(seed_cache(tmp_path / 'ra', 1), Console(id=1, name='Test'))
    subject = MatchSubject(rom)
    assert subject.candidates

    def fail(*args: object) -> None:
        raise AssertionError('The games were read')

    monkeypatch.setattr(RetroAchievementsCache, 'games', fail)
    assert database._match_untrimmed((subject,)) == ((),)


def test_records(make: MakeDatabase, rom: _Trimmed, tmp_path: Path) -> None:
    '''Records of restored data MUST name the part with it, and files that only trimmed ROMs supply MUST be listed as such.'''
    database = make(
        entry('Game', item(full()), item(b'missing')),
        entry('Bad', EntryItem(name='bad.bin', size=64, hashes=item(full()).hashes, dump_status=DumpStatus.BAD)),
    )
    collection = DatabaseCollection((database,))
    assembler = GameAssembler(collection)
    subject = MatchSubject(rom)
    records = match_records(subject, collection.match_subject(subject), collection, 'trimmed')

    assert {(record.entry, record.item, record.part, record.size, record.image) for record in records} == {
        (0, 0, 'untrimmed-64-ff', 64, False), (1, 0, 'untrimmed-64-ff', 64, False),
    }
    assert {record.derivations for record in records} == {frozenset({ViewDerivation.PADDING_RESTORED})}

    assembler.add(records)
    assert [(found.missing, found.trimmed_only) for found in assembler.coverage(('sha1',))] == [((1,), (0,)), ((), (0,))]

    subject = MatchSubject(load(tmp_path, full(), 'full.bin'))
    assembler.add(match_records(subject, collection.match_subject(subject), collection, 'full'))
    assert [(found.missing, found.trimmed_only) for found in assembler.coverage(('sha1',))] == [((1,), ()), ((), ())]
