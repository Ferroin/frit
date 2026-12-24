# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.assembly.'''

from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import pickle

lazy from io import BytesIO
lazy from itertools import permutations

import pytest

from frit.core.dat.assembly import SHEET_EXTENSIONS, GameAssembler, IncompleteGame, MatchRecord, UnusedReason, UnusedSource, match_records
from frit.core.dat.types import DatabaseEntry, DumpStatus, EntryItem, ItemKind
from frit.core.rom.base import ROMFile, ROMView, ROMViewRole, ViewDerivation
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.match import MatchSubject
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from tests.disc_descriptors import DescriptorTrack, write_ccd, write_companion_cue, write_mds, write_toc
lazy from tests.helpers import ViewHashes

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

    from frit.core.rom.base import ROM

    from .conftest import MemoryDatabaseFactory

ACCEPTED: Final = frozenset({ViewDerivation.PATCHED, ViewDerivation.EXTRACTED, ViewDerivation.DECOMPRESSED})


@dataclass(slots=True, kw_only=True)
class FakeROM:
    '''Stand-in for a ROM providing only what matching uses.'''
    match_views: tuple[ROMView, ...]
    match_unreproducible: frozenset[str] = frozenset()
    path: Path = Path('game.bin')
    serial: str | None = None
    identifier: str = ''

    @property
    def hashes(self: Self) -> ViewHashes:
        return ViewHashes({'retroachievements_hash': self.identifier, 'libretro_crc': ''})


def item(name: str, data: bytes = b'', *, kind: ItemKind = ItemKind.ROM, dump_status: DumpStatus = DumpStatus.GOOD) -> EntryItem:
    '''Return a file of an entry recorded with the size and SHA-1 of its data, which is its name by default.'''
    data = data or name.encode()
    digest = hashlib.sha1(data, usedforsecurity=False).hexdigest()
    return EntryItem(name=name, size=len(data), hashes=frozendict({'sha1': digest}), kind=kind, dump_status=dump_status)


def view(name: str, *derivations: ViewDerivation, data: bytes = b'', part: str | None = None) -> ROMView:
    '''Return a view of the data of the file `name` from item(), which is STORED unless derivations are given.'''
    return ROMView(
        name=name, role=ROMViewRole.DERIVED if derivations else ROMViewRole.STORED,
        data=ROMFile(file=BytesIO(data or name.encode()), name=name), part=part, derivations=frozenset(derivations),
        path=None if derivations else Path(name),
    )


def record(source: str, item: int, *, entry: int = 0, database: int = 0, derivations: frozenset[ViewDerivation] | None = None,
           unreproducible: frozenset[str] = frozenset(), sheet: str | None = None, disk: bool = False) -> MatchRecord:
    '''Return a record of a stored file, or of derived data if `derivations` is given.'''
    return MatchRecord(
        source=source, database=database, entry=entry, item=item, part='raw', path=None,
        role=ROMViewRole.STORED if derivations is None else ROMViewRole.DERIVED, derivations=derivations or frozenset(),
        matched=frozenset({'sha1'}), size=1, disk=disk, unreproducible=unreproducible, sheet=sheet,
        image=bool(derivations and derivations & {ViewDerivation.EXTRACTED, ViewDerivation.DECOMPRESSED}),
    )


def track(source: str, item: int, *, entry: int = 0) -> MatchRecord:
    '''Return a record of a track inside a disc image that cannot reproduce its CUE sheet.'''
    return record(source, item, entry=entry, derivations=frozenset({ViewDerivation.EXTRACTED}), unreproducible=frozenset({'.cue', '.gdi'}))


type Assemble = Callable[..., GameAssembler]


@pytest.fixture
def assemble(memory_database: MemoryDatabaseFactory) -> Assemble:
    '''Provide a function that adds records to an assembler for a collection of one database with entries of the given items.'''
    def run(entries: tuple[tuple[EntryItem, ...], ...], *records: MatchRecord, accepted: frozenset[ViewDerivation] = ACCEPTED) -> GameAssembler:
        database = memory_database(DatabaseEntry(name=f'Game {index}', items=items) for index, items in enumerate(entries))
        assembler = GameAssembler(DatabaseCollection((database,)), accepted)
        assembler.add(records)
        return assembler
    return run


def _records(rom: FakeROM | ROM, collection: DatabaseCollection, source: str = 'rom') -> tuple[MatchRecord, ...]:
    subject = MatchSubject(cast('ROM', rom))
    return match_records(subject, collection.match_subject(subject), collection, source)


DISC: Final = (item('Game.cue'), item('Game (Track 1).bin'), item('Game (Track 2).bin'))


def test_several_sources(assemble: Assemble) -> None:
    '''A game MUST be complete once its files are supplied by any number of sources, whatever order they are added in.'''
    records = (record('a', 0), record('b', 1), record('c', 2), record('d', 2), track('disc', 1), track('disc', 2), record('e', 0, entry=1))
    entries = (DISC, DISC)
    results = []

    for order in permutations(records):
        assembler = assemble(entries, *order)
        results.append((assembler.games(), assembler.incomplete(), assembler.unused()))

    assert all(result == results[0] for result in results)
    games, incomplete, unused = results[0]
    assert len(games) == 1
    assert (games[0].database, games[0].entry, games[0].required, games[0].direct) == (0, 0, (0, 1, 2), True)
    assert games[0].items == {
        0: frozenset({records[0]}), 1: frozenset({records[1]}), 2: frozenset({records[2], records[3]}),
    }
    assert games[0].images == {'disc': frozenset({records[4], records[5]})}
    assert incomplete == (IncompleteGame(database=0, entry=1, missing=(1, 2)),)
    assert unused == {'e': UnusedSource(reasons=frozenset({UnusedReason.INCOMPLETE}), entries=frozenset({(0, 1)}))}


def test_records_added_later(assemble: Assemble) -> None:
    '''Records added after the games were read MUST be taken into account.'''
    assembler = assemble(((item('a'), item('b')),), record('a', 0))
    assert assembler.games() == ()

    assembler.add((record('b', 1),))

    assert len(assembler.games()) == 1
    assert assembler.incomplete() == ()


def test_same_records_added_again(assemble: Assemble) -> None:
    '''A ROM found twice MUST NOT change the result.'''
    records = (record('a', 0), track('disc', 1), track('disc', 2))

    assert assemble((DISC,), *records, *records).games() == assemble((DISC,), *records).games()


def test_order(memory_database: MemoryDatabaseFactory) -> None:
    '''Games MUST be in the order of the databases, and then of their entries.'''
    databases = tuple(memory_database((DatabaseEntry(name=name, items=(item('a'),)) for name in ('Z', 'A')), name=name) for name in ('z', 'a'))
    assembler = GameAssembler(DatabaseCollection(databases), ())
    assembler.add(record('a', 0, database=database, entry=entry) for database, entry in ((1, 1), (1, 0), (0, 1), (0, 0)))

    assert [(game.database, game.entry) for game in assembler.games()] == [(0, 0), (0, 1), (1, 0), (1, 1)]


def test_files_not_required(assemble: Assemble) -> None:
    '''Undumped files and samples MUST NOT be required, but MUST be listed if they are supplied.'''
    items = (item('a'), item('bad', dump_status=DumpStatus.NODUMP), item('sound', kind=ItemKind.SAMPLE))
    games = assemble((items,), record('a', 0), record('s', 2)).games()

    assert [game.required for game in games] == [(0,)]
    assert set(games[0].items) == {0, 2}


def test_unused_with_image_game(assemble: Assemble) -> None:
    '''Sources that cannot complete a game which is only complete as a disc image MUST be unused, even if they match its files.'''
    entry = (*DISC[1:], item('sound', kind=ItemKind.SAMPLE))
    records = (track('disc', 0), track('disc', 1), record('part', 0), record('sound', 2))
    assembler = assemble((entry,), *records)

    assert [(game.direct, set(game.images)) for game in assembler.games()] == [(False, {'disc'})]
    assert {source: unused.reasons for source, unused in assembler.unused().items()} == {
        'part': {UnusedReason.INCOMPLETE}, 'sound': {UnusedReason.INCOMPLETE},
    }
    # They are usable once the game is also complete without the image.
    assembler.add((record('other', 1),))
    assert assembler.unused() == {}


def test_nothing_required(assemble: Assemble) -> None:
    '''An entry without required files MUST NOT be complete.'''
    assembler = assemble(((item('sound', kind=ItemKind.SAMPLE),),), record('s', 0), track('image', 0))

    assert assembler.games() == ()
    assert assembler.incomplete() == (IncompleteGame(database=0, entry=0, missing=()),)


def test_clone_and_parent(memory_database: MemoryDatabaseFactory) -> None:
    '''Files listed for a clone and its parent MUST be required for both, and supplied to both by one source.'''
    database = memory_database((
        DatabaseEntry(name='parent', items=(item('shared'), item('parent'))),
        DatabaseEntry(name='clone', parent='parent', items=(item('shared'), item('clone'))),
    ))
    collection = DatabaseCollection((database,))
    assembler = GameAssembler(collection, ())
    for name in ('shared', 'clone'):
        assembler.add(_records(FakeROM(match_views=(view(name),)), collection, name))

    assert [game.entry for game in assembler.games()] == [1]
    assert assembler.incomplete() == (IncompleteGame(database=0, entry=0, missing=(1,)),)
    assert assembler.unused() == {}


def test_image(assemble: Assemble) -> None:
    '''A disc image MUST supply every file by itself except a sheet it cannot reproduce, and MUST NOT supply single tracks.'''
    whole = assemble((DISC,), track('image', 1), track('image', 2))
    partial = assemble((DISC,), track('image', 1), record('cue', 0), record('bin', 2))
    split = assemble((DISC,), track('one', 1), track('two', 2))

    assert [(game.direct, set(game.images), game.items) for game in whole.games()] == [(False, {'image'}, {})]
    assert partial.games() == ()
    assert partial.incomplete() == (IncompleteGame(database=0, entry=0, missing=()),)
    assert split.incomplete() == (IncompleteGame(database=0, entry=0, missing=(0,)),)


def test_image_other_missing_file(assemble: Assemble) -> None:
    '''A file missing from an image that is not a sheet it cannot reproduce MUST make the game incomplete.'''
    items = (*DISC, item('Game.sbi'))

    assert assemble((items,), track('image', 1), track('image', 2)).games() == ()
    assert assemble((items,), track('image', 0)).games() == ()


def test_image_extra_track(memory_database: MemoryDatabaseFactory) -> None:
    '''Tracks of an image that no database lists MUST have no effect.'''
    collection = DatabaseCollection((memory_database((DatabaseEntry(name='Game', items=DISC),)),))
    tracks = (view(name, ViewDerivation.EXTRACTED) for name in (*(x.name for x in DISC[1:]), 'Track 3'))
    views = (view('image.chd', data=b'chd', part='raw'), *tracks)
    records = _records(FakeROM(match_views=views, match_unreproducible=frozenset({'.cue'})), collection)
    assembler = GameAssembler(collection, ACCEPTED)
    assembler.add(records)

    assert [(found.item, found.image, found.sheet, found.unreproducible) for found in records] == [
        (1, True, None, frozenset({'.cue'})), (2, True, None, frozenset({'.cue'})),
    ]
    assert [set(game.images) for game in assembler.games()] == [{'rom'}]


@pytest.mark.parametrize('extension', sorted(SHEET_EXTENSIONS))
@pytest.mark.parametrize('compressed', (False, True))
def test_sheet(extension: str, compressed: bool, memory_database: MemoryDatabaseFactory) -> None:
    '''The sheet of a ROM with separate files MUST be recorded for exactly those entries it does not match.'''
    tracks = DISC[1:]
    collection = DatabaseCollection((memory_database((
        DatabaseEntry(name='Same', items=(item(f'same{extension}', b'sheet'), *tracks)),
        DatabaseEntry(name='Other', items=(item(f'other{extension.upper()}', b'other'), *tracks)),
        DatabaseEntry(name='Without', items=tracks),
        DatabaseEntry(name='Wrong', items=(item('wrong.xyz'), *tracks)),
        DatabaseEntry(name='Two', items=(item(f'1{extension}', b'one'), item(f'2{extension}', b'two'), *tracks)),
    )),))
    sheet = view(f'Disc{extension.upper()}', data=b'sheet', part='raw')
    if compressed:
        sheet = replace(sheet, name=f'{sheet.name}.gz', path=None)
    records = _records(FakeROM(match_views=(sheet, *(view(x.name) for x in tracks))), collection)
    assembler = GameAssembler(collection, ACCEPTED)
    assembler.add(records)

    assert {(found.entry, found.sheet) for found in records} == {(0, None), *((entry, extension) for entry in range(1, 5))}
    assert [(game.entry, game.direct, set(game.images)) for game in assembler.games()] == [
        (0, True, set()), (1, False, {'rom'}), (2, False, {'rom'}),
    ]


def test_no_sheet(memory_database: MemoryDatabaseFactory) -> None:
    '''Tracks without any sheet MUST NOT be enough if the database lists one, and are enough if it does not.'''
    collection = DatabaseCollection((memory_database((
        DatabaseEntry(name='Game', items=DISC), DatabaseEntry(name='Tracks', items=DISC[1:]),
    )),))
    assembler = GameAssembler(collection, ACCEPTED)
    for name in ('Game (Track 1).bin', 'Game (Track 2).bin'):
        assembler.add(_records(FakeROM(match_views=(view(name),)), collection, name))

    assert [(game.entry, game.direct) for game in assembler.games()] == [(1, True)]


def test_sheet_of_other_kind(assemble: Assemble) -> None:
    '''A CloneCD sheet MUST NOT take the place of a CUE sheet.'''
    assert assemble((DISC,), record('ccd', 1, sheet='.ccd'), record('ccd', 2, sheet='.ccd')).games() == ()


def test_sheet_from_another_source(assemble: Assemble) -> None:
    '''The tracks of a ROM whose sheet does not match MUST be combined with a matching sheet of another source.'''
    records = (record('rom', 1, sheet='.cue'), record('rom', 2, sheet='.cue'), record('sheet', 0))
    game, = assemble((DISC,), *records).games()

    assert game.direct
    assert set(game.images) == {'rom'}


@pytest.mark.parametrize('kind', ('ccd', 'cue', 'mds', 'toc'))
def test_loaded_sheet(kind: str, tmp_path: Path, memory_database: MemoryDatabaseFactory) -> None:
    '''The sheets of loaded disc images MUST be recognized.'''
    tracks = (DescriptorTrack(number=1, mode='MODE1', data=bytes(2352), lba=0),)
    match kind:
        case 'cue':
            path = write_companion_cue(tmp_path)
        case 'ccd':
            path = write_ccd(tmp_path, tracks)
        case 'mds':
            path = write_mds(tmp_path, tracks)
        case _:
            path = write_toc(tmp_path, tracks)

    data = next(file for file in tmp_path.iterdir() if file.suffix in {'.bin', '.img', '.mdf'})
    collection = DatabaseCollection((memory_database((DatabaseEntry(name='Game', items=(item('x', data.read_bytes()),)),)),))
    record, = _records(FORMAT_REGISTRY[f'unknown-{kind}'](path), collection)

    assert (record.sheet, record.path, record.image) == (f'.{kind}', data, False)


def test_derivations(assemble: Assemble) -> None:
    '''Stored files and disks MUST always be accepted, and derived data only if all of its derivations are stated and accepted.'''
    entries = ((item('a'),),)
    header, patched = ViewDerivation.HEADER_REMOVED, ViewDerivation.PATCHED

    def reasons(record: MatchRecord, accepted: frozenset[ViewDerivation] = ACCEPTED) -> frozenset[UnusedReason] | None:
        assembler = assemble(entries, record, accepted=accepted)
        assert bool(assembler.games()) is not bool(assembler.unused())
        assert assembler.incomplete() == ()
        return None if assembler.games() else assembler.unused()['x'].reasons

    assert reasons(record('x', 0)) is None
    assert reasons(record('x', 0), frozenset()) is None
    assert reasons(record('x', 0, derivations=frozenset(), disk=True)) is None
    assert reasons(record('x', 0, derivations=frozenset({patched}))) is None
    assert reasons(record('x', 0, derivations=frozenset())) == {UnusedReason.UNSUPPORTED}
    assert reasons(record('x', 0, derivations=frozenset({header}))) == {UnusedReason.HEADER}
    assert reasons(record('x', 0, derivations=frozenset({header, patched}))) == {UnusedReason.HEADER}
    assert reasons(record('x', 0, derivations=frozenset({header})), frozenset({header})) is None
    assert reasons(record('x', 0, derivations=frozenset({patched})), frozenset()) == {UnusedReason.REFUSED}


@pytest.mark.parametrize('accepted', (True, False))
def test_compressed(accepted: bool, assemble: Assemble) -> None:
    '''The data of a compressed ROM MUST be usable as a whole only if DECOMPRESSED is accepted.'''
    compressed = record('zcci', 0, derivations=frozenset({ViewDerivation.DECOMPRESSED}))
    assembler = assemble(((item('game.cci'),),), compressed, accepted=ACCEPTED if accepted else ACCEPTED - {ViewDerivation.DECOMPRESSED})

    assert [set(game.images) for game in assembler.games()] == ([{'zcci'}] if accepted else [])
    assert set(assembler.unused()) == (set() if accepted else {'zcci'})


def test_match_records(memory_database: MemoryDatabaseFactory) -> None:
    '''Records MUST hold the positions of the match and the origin of the data, leave out identifiers, and be picklable.'''
    identified = EntryItem(name='identified', hashes=frozendict({'retroachievements_hash': 'abc'}))
    collection = DatabaseCollection((
        memory_database((DatabaseEntry(name='Other', items=(identified,)),)),
        memory_database((DatabaseEntry(name='Unrelated', items=(item('x'),)), DatabaseEntry(name='Game', items=(item('y'), item('game.bin'))))),
    ))
    patched = replace(view('game.bin', ViewDerivation.PATCHED), part='patched')
    records = _records(FakeROM(match_views=(patched,), identifier='abc'), collection, 'source')

    assert records == (MatchRecord(
        source='source', database=1, entry=1, item=1, part='patched', path=None, role=ROMViewRole.DERIVED,
        derivations=frozenset({ViewDerivation.PATCHED}), matched=frozenset({'sha1'}), size=8,
    ),)
    assert pickle.loads(pickle.dumps(records)) == records


def test_disk_record(get_test_data: Callable[[str], Path], memory_database: MemoryDatabaseFactory) -> None:
    '''A match by the SHA-1 in the header of a CHD file MUST be recorded as such, and be accepted.'''
    data = get_test_data('chd-raw.chd').read_bytes()
    sha1 = bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex()
    disk = EntryItem(name='disk', hashes=frozendict({'sha1': sha1}), kind=ItemKind.DISK)
    collection = DatabaseCollection((memory_database((DatabaseEntry(name='Game', items=(disk,)),)),))
    records = _records(FakeROM(match_views=(view('disk.chd', data=data),)), collection)
    assembler = GameAssembler(collection, ())
    assembler.add(records)

    assert [(found.disk, found.size) for found in records] == [(True, len(data))]
    assert [game.direct for game in assembler.games()] == [True]
