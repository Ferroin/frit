# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.formats.ra_json.

   The snapshot layout is defined by frit, as documented in
   frit.core.dat.retroachievements.snapshot. The RetroAchievements hash of a
   Master System ROM is the MD5 of the whole file, as computed by rcheevos.'''

from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import json

lazy from io import BytesIO
lazy from shutil import copyfile
lazy from zipfile import ZipFile

import pytest

from frit.core.dat.registry import DATABASE_REGISTRY
from frit.core.dat.retroachievements.api import Console, Game, GameHash
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.formats import ra_json
lazy from frit.core.dat.formats.ra_json import RetroAchievementsSnapshot
lazy from frit.core.dat.match import MatchKind, MatchSubject
lazy from frit.core.dat.retroachievements.snapshot import INDEX, Snapshot, encode_chunk, write_snapshot
lazy from frit.core.dat.types import SupportStatus
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from frit.core.util import path_fingerprint

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from pathlib import Path
    from typing import Final

    from frit.core.file import FileObjectInfo
    from frit.core.rom.base import ROM

CONSOLE: Final = Console(id=11, name='Master System')


def _snapshot(md5: str = 'a' * 32, filler: int = 150) -> Snapshot:
    games = tuple(Game(id=100 + i, title=f'Filler {i}', console_id=11, hashes=(GameHash(md5=f'{i * 2:032x}'),)) for i in range(filler))

    return Snapshot(
        console=CONSOLE,
        created='2026-01-01T00:00:00+00:00',
        games=(
            *games,
            Game(id=1, title='Game', console_id=11, achievements=2, hashes=(GameHash(md5=md5, name='Game.sms'), GameHash(md5='f' * 32))),
            Game(id=2, title='Patched', console_id=11, achievements=2, hashes=(GameHash(md5=md5, patch_url='https://example.invalid/p.zip'),)),
        ),
    )


def _rom(get_test_data: Callable[[str], Path], tmp_path: Path) -> tuple[SMSModern, str]:
    rom_path = tmp_path / 'game.sms'
    copyfile(get_test_data('synthetic.sms'), rom_path)
    return SMSModern(rom_path), hashlib.md5(rom_path.read_bytes(), usedforsecurity=False).hexdigest()


class _Reads:
    '''Records the chunk files read by snapshots.'''
    __slots__ = ('names',)

    def __init__(self: _Reads, monkeypatch: pytest.MonkeyPatch) -> None:
        self.names: list[str] = []
        original = ra_json.open_file

        def recording(path: Path, /, *, skip_container_formats: Collection[str] = ()) -> FileObjectInfo:
            self.names.append(path.name)
            return original(path, skip_container_formats=skip_container_formats)

        monkeypatch.setattr(ra_json, 'open_file', recording)


def test_metadata() -> None:
    '''The format MUST be registered with the specified ID and extension.'''
    assert RetroAchievementsSnapshot.META.id == 'frit-ra-json'
    assert RetroAchievementsSnapshot.META.file_extensions == {'.json'}
    assert DATABASE_REGISTRY['frit-ra-json'] is RetroAchievementsSnapshot


def test_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Snapshots MUST load from their index, reading each chunk only when its entries are first needed.'''
    directory = write_snapshot(_snapshot(), tmp_path)
    reads = _Reads(monkeypatch)
    database = RetroAchievementsSnapshot(directory / INDEX)
    names = [file.name for file in database.snapshot_index.files]

    assert reads.names == []
    assert database.console == CONSOLE
    assert database.name == 'RetroAchievements - Master System'
    assert database.metadata.date == '2026-01-01T00:00:00+00:00'
    assert database.metadata.extra == {'console_id': 11, 'created': '2026-01-01T00:00:00+00:00'}
    assert len(database) == 153
    assert len(names) == 2
    assert reads.names == []

    assert database[0].name == 'Filler 0'
    assert reads.names == [names[0]]
    assert database[-1].name == 'Game'
    assert database[-1].items[0].hashes == {'retroachievements_hash': 'f' * 32}
    assert reads.names == names
    assert [entry.name for entry in database[150:]] == ['Game', 'Patched', 'Game']
    assert [entry.name for entry in database][:2] == ['Filler 0', 'Filler 1']
    assert reads.names == names

    with pytest.raises(IndexError):
        database[153]

    games = database.games
    assert len(games) == 152
    assert games[-2].hashes == (GameHash(md5='a' * 32, name='Game.sms'), GameHash(md5='f' * 32))
    assert database.entries_named('Patched')[0].identifiers == {'game_id': '2'}


@pytest.mark.parametrize('remove', (False, True))
def test_chunk_dependencies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, remove: bool) -> None:
    '''A changed or missing chunk invalidates a cached snapshot without changing the index.'''
    directory = write_snapshot(_snapshot(), tmp_path)
    index = directory / INDEX
    reads = _Reads(monkeypatch)
    database = RetroAchievementsSnapshot(index)
    paths = tuple(directory / chunk.name for chunk in database.snapshot_index.files)
    assert database.dependencies == tuple((path, path_fingerprint(path)) for path in paths)
    assert reads.names == []

    cache = DiskCache(tmp_path / 'cache')
    cache.store(database)
    candidates = ((index, RetroAchievementsSnapshot),)
    assert len(cache.load_cached(candidates)) == 1

    if remove:
        paths[0].unlink()
    else:
        with paths[0].open('ab') as stream:
            stream.write(b'changed')

    assert database.source_fingerprint == path_fingerprint(index)
    assert not cache.load_cached(candidates)
    assert RetroAchievementsSnapshot(index).dependencies[0] == (paths[0], path_fingerprint(paths[0]))


def test_mem_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''At most `mem_entries` chunks MUST be kept in memory, discarding the least recently used first, and entries MUST NOT be kept.'''
    directory = write_snapshot(_snapshot(filler=250), tmp_path)
    reads = _Reads(monkeypatch)
    database = RetroAchievementsSnapshot(directory / INDEX, mem_entries=2)
    names = [file.name for file in database.snapshot_index.files]

    assert database.mem_entries == 2
    assert len(names) == 3

    database[0]
    database[100]
    database[1]
    assert reads.names == names[:2]

    database[200]
    database[0]
    assert reads.names == names[:3]

    database[100]
    assert reads.names == [*names[:3], names[1]]

    entries = database._entries
    assert [entry.name for entry in entries] == [entry.name for entry in database]
    assert database._entries is not entries
    assert database.entries_named('Patched')[0].identifiers == {'game_id': '2'}
    del reads.names[:]
    database[0]
    assert reads.names == names[:1]

    assert RetroAchievementsSnapshot(directory / INDEX, mem_entries=None).mem_entries is None
    assert RetroAchievementsSnapshot(directory / INDEX).mem_entries == 16

    root = tmp_path / 'ra'
    root.mkdir()
    write_snapshot(_snapshot(), root)
    scanned = DatabaseCollection.scan(root, mem_entries=1)[0]
    assert isinstance(scanned, RetroAchievementsSnapshot)
    assert scanned.mem_entries == 1


def test_concurrent_reads(tmp_path: Path) -> None:
    '''Entries MUST be read correctly by several threads at once while chunks are being discarded.'''
    from threading import Barrier, Thread

    directory = write_snapshot(_snapshot(filler=250), tmp_path)
    expected = [entry.name for entry in RetroAchievementsSnapshot(directory / INDEX, mem_entries=None)]
    database = RetroAchievementsSnapshot(directory / INDEX, mem_entries=1)
    barrier = Barrier(4)
    errors: list[BaseException] = []

    def worker(offset: int) -> None:
        barrier.wait()

        try:
            for n in range(len(expected)):
                index = (n * 101 + offset) % len(expected)
                assert database[index].name == expected[index]
        except BaseException as exc:
            errors.append(exc)

    threads = [Thread(target=worker, args=(offset,)) for offset in range(4)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert errors == []


def test_detection(tmp_path: Path) -> None:
    '''Snapshot indexes MUST be detected by their format field, and chunk files MUST NOT be detected.'''
    directory = write_snapshot(_snapshot(), tmp_path)
    renamed = tmp_path / 'index.bin'
    renamed.write_bytes((directory / INDEX).read_bytes())
    other = tmp_path / 'other.json'
    other.write_text('{"format":"something else"}')

    assert RetroAchievementsSnapshot.file_match(directory / INDEX) is FormatMatch.FULL_MATCH
    assert RetroAchievementsSnapshot.file_match(renamed) is FormatMatch.STRUCTURE_MATCH
    assert RetroAchievementsSnapshot.file_match(other) is FormatMatch.BAD_STRUCTURE

    for chunk in directory.glob('*.json.zst'):
        assert DATABASE_REGISTRY.best_format(chunk) is None


def test_invalid(tmp_path: Path) -> None:
    '''Invalid indexes MUST be rejected when loaded, and chunks not matching the index when read.'''
    path = tmp_path / 'index.json'
    path.write_text('{"format":"frit-ra-json","version":2}')

    with pytest.raises(InvalidFormat):
        RetroAchievementsSnapshot(path)

    directory = write_snapshot(_snapshot(filler=0), tmp_path)
    chunk = next(directory.glob('*.json.zst'))
    chunk.write_bytes(encode_chunk(_snapshot(filler=0).entries()[:1]))

    with pytest.raises(InvalidFormat):
        len(RetroAchievementsSnapshot(directory / INDEX)[0].items)


def test_match(get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ROMs MUST match scanned snapshots by their RetroAchievements hash, reading only the chunks that may hold it.'''
    rom, md5 = _rom(get_test_data, tmp_path)
    root = tmp_path / 'ra'
    root.mkdir()
    write_snapshot(_snapshot(md5), root)
    collection = DatabaseCollection.scan(root)
    reads = _Reads(monkeypatch)
    database = collection[0]
    assert isinstance(database, RetroAchievementsSnapshot)
    expected = [file.name for file in database.snapshot_index.files if file.covers(md5)]

    matches = collection.match(rom)

    assert [type(database) for database in collection] == [RetroAchievementsSnapshot]
    assert [(m.entry.name, m.kind, m.support, m.index) for m in matches] == [
        ('Game', MatchKind.IDENTIFIER, SupportStatus.SUPPORTED, matches[0].index),
        ('Patched', MatchKind.IDENTIFIER, SupportStatus.UNSUPPORTED, matches[0].index + 1),
    ]
    assert database[matches[0].index].name == 'Game'
    assert matches[0].details['hash_name'] == 'Game.sms'
    assert matches[1].details['patch_required'] is True
    assert matches[0].identifiers == frozenset({'retroachievements_hash'})
    assert reads.names == expected
    assert len(expected) == 1
    assert collection.match(rom, minimum=MatchKind.PARTIAL) == ()
    assert [(m.entry.name, m.kind) for m in collection.match(rom, minimum=MatchKind.NAME)] == [
        ('Game', MatchKind.IDENTIFIER),
        ('Patched', MatchKind.IDENTIFIER),
        ('Game', MatchKind.NAME),
    ]
    assert database._load_entries(BytesIO()) == database._entries


def test_match_without_hash(tmp_path: Path) -> None:
    '''ROMs without a usable hash, or for another console, MUST NOT match.'''
    directory = write_snapshot(_snapshot(), tmp_path)
    database = RetroAchievementsSnapshot(directory / INDEX)

    class FakeROM:
        __slots__ = ()
        path = tmp_path / 'game.sms'
        serial = None
        hashes = {'retroachievements_hash': 'Not Supported', 'libretro_crc': ''}
        match_views = ()
        match_unreproducible: frozenset[str] = frozenset()

        class META:
            __slots__ = ()

            id = 'synthetic'
            platform = 'Sega Master System / Mark III'

    assert database.match_subject(MatchSubject(cast('ROM', FakeROM()))) == ()


def test_archive(tmp_path: Path) -> None:
    '''Snapshots MUST load from archives, reading their chunks from the same archive.'''
    directory = write_snapshot(_snapshot(), tmp_path)
    archive = tmp_path / 'ra.zip'

    with ZipFile(archive, 'w') as output:
        for path in directory.iterdir():
            output.write(path, f'11/{path.name}')

    collection = DatabaseCollection.scan(archive)

    assert len(collection) == 1
    assert len(collection[0]) == 153
    assert collection[0][-1].name == 'Game'


def test_archive_drive_name(tmp_path: Path) -> None:
    '''Chunks with names that look like they start with a drive letter MUST be read from the archive of the index.'''
    directory = write_snapshot(_snapshot(filler=1), tmp_path)
    index = json.loads((directory / INDEX).read_bytes())
    archive = tmp_path / 'ra.zip'

    with ZipFile(archive, 'w') as output:
        for number, file in enumerate(index['files']):
            data = (directory / file['name']).read_bytes()
            file['name'] = f'x:{number}'
            output.writestr(file['name'], data)

        output.writestr(INDEX, json.dumps(index))

    snapshot = RetroAchievementsSnapshot(archive / INDEX)

    assert len(tuple(snapshot)) == 4
    assert [path for path, _ in snapshot.dependencies] == [archive / f'./x:{number}' for number in range(len(index['files']))]
