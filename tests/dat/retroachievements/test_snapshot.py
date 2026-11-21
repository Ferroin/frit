# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.dat.retroachievements.snapshot.

   The snapshot layout is defined by frit, as documented in the module.'''

from typing import TYPE_CHECKING
lazy import json

lazy from compression import zstd
lazy from datetime import UTC, datetime, timedelta, timezone
lazy from types import SimpleNamespace

import pytest

from frit.dat.retroachievements.api import Console, Game, GameHash
from frit.dat.retroachievements.snapshot import (
    ENTRIES_PER_FILE,
    INDEX,
    IndexFile,
    InvalidSnapshot,
    Snapshot,
    SnapshotEntry,
    SnapshotIndex,
    chunk_entries,
    decode_chunk,
    encode_chunk,
    prepare_dump,
    read_snapshot,
    write_snapshot,
)
lazy from frit.dat.retroachievements import api, snapshot as snapshot_module

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.dat.retroachievements.api import RetroAchievementsClient

    from .conftest import FakeAPI

CONSOLE: Final = Console(id=11, name='Master System')
HIGH: Final = 'f' * 32
LOW: Final = '0' * 31 + '1'
MIDDLE: Final = '8' + '0' * 31

SNAPSHOT: Final = Snapshot(
    console=CONSOLE,
    created='2026-01-01T00:00:00+00:00',
    games=(
        Game(
            id=1, title='Game', console_id=11, achievements=2, leaderboards=1, points=10, modified='2025-12-31 23:59:59',
            hashes=(
                GameHash(md5=HIGH, name='Game.sms', labels=('nointro',), patch_url='https://example.invalid/p.zip'),
                GameHash(md5=LOW),
            ),
        ),
        Game(id=2, title='Other', console_id=11, hashes=(GameHash(md5=MIDDLE),)),
        Game(id=3, title='No Hashes', console_id=11),
    ),
)

CHUNK_JSON: Final = (
    '{"entries":[{"md5":"' + LOW + '","game":{"id":1,"title":"Game","achievements":2,"leaderboards":1,"points":10,'
    '"modified":"2025-12-31 23:59:59"}},{"md5":"' + MIDDLE + '","game":{"id":2,"title":"Other","achievements":0,'
    '"leaderboards":0,"points":0}},{"md5":"' + HIGH + '","name":"Game.sms","labels":["nointro"],'
    '"patch_url":"https://example.invalid/p.zip","game":{"id":1,"title":"Game","achievements":2,"leaderboards":1,"points":10,'
    '"modified":"2025-12-31 23:59:59"}}]}'
)

INDEX_JSON: Final = (
    '{"format":"frit-ra-json","version":1,"created":"2026-01-01T00:00:00+00:00","console":{"id":11,"name":"Master System"},'
    '"files":[{"name":"' + LOW + '.json.zst","first":"' + LOW + '","last":"' + HIGH + '","count":3}]}'
)


def _game(game_id: int, *hashes: str) -> Game:
    return Game(id=game_id, title=f'Game {game_id}', console_id=11, hashes=tuple(GameHash(md5=h) for h in hashes))


def test_entries() -> None:
    '''Entries MUST be the hashes of the games, sorted by hash as an integer and then by game ID, leaving out invalid hashes.'''
    snapshot = Snapshot(console=CONSOLE, created='x', games=(_game(2, 'a' * 32, 'not-a-hash'), _game(1, 'A' * 32), _game(3, '9' * 32)))
    entries = Snapshot(console=CONSOLE, created='x', games=(_game(2, 'a' * 32), _game(1, 'a' * 32), _game(3, '9' * 32))).entries()

    assert [(e.game.id, e.hash.md5) for e in entries] == [(3, '9' * 32), (1, 'a' * 32), (2, 'a' * 32)]
    assert entries[1].game.hashes == (entries[1].hash,)
    assert [e.hash.md5 for e in snapshot.entries()] == ['9' * 32, 'a' * 32]
    assert [e.key for e in SNAPSHOT.entries()] == [(1, 1), (int(MIDDLE, 16), 2), (int(HIGH, 16), 1)]


def test_chunk_encoding() -> None:
    '''Chunks MUST be minified JSON compressed with zstd, leaving out unknown optional fields, and decode to their entries.'''
    entries = SNAPSHOT.entries()
    data = encode_chunk(entries)

    assert zstd.decompress(data).decode('utf-8') == CHUNK_JSON
    assert decode_chunk(data, 11) == entries
    assert decode_chunk(CHUNK_JSON.encode('utf-8'), 11) == entries
    assert decode_chunk(CHUNK_JSON.replace(LOW, LOW.upper(), 1).encode('utf-8'), 11) == entries


def test_index_encoding() -> None:
    '''Indexes MUST be minified JSON listing the range and count of each chunk.'''
    index = SnapshotIndex(
        console=CONSOLE,
        created='2026-01-01T00:00:00+00:00',
        files=(IndexFile(name=f'{LOW}.json.zst', first=LOW, last=HIGH, count=3),),
    )

    assert index.to_json().decode('utf-8') == INDEX_JSON
    assert SnapshotIndex.from_json(INDEX_JSON.encode('utf-8')) == index
    assert index.count == 3


def test_index_lookup() -> None:
    '''Index lookups MUST find every chunk whose range covers a hash, comparing hashes as integers.'''
    index = SnapshotIndex(console=CONSOLE, created='x', files=(
        IndexFile(name='a', first='0' * 32, last='0' * 30 + 'ff', count=1),
        IndexFile(name='b', first='0' * 30 + 'ff', last='9' * 32, count=1),
        IndexFile(name='c', first='a' * 32, last='f' * 32, count=1),
    ))

    assert index.files_for('0' * 30 + 'ff') == (0, 1)
    assert index.files_for('0' * 29 + '100') == (1,)
    assert index.files_for('a' * 32) == (2,)
    assert index.files_for('not a hash') == ()


def _modified(source: str, **changes: object) -> bytes:
    value = json.loads(source)

    for path, new in changes.items():
        target = value
        *parents, key = path.split('__')

        for parent in parents:
            target = target[int(parent)] if parent.isdigit() else target[parent]

        if new is None:
            del target[key]
        else:
            target[key] = new

    return json.dumps(value).encode('utf-8')


@pytest.mark.parametrize('data', (
    b'not json',
    b'[]',
    _modified(INDEX_JSON, format='other'),
    _modified(INDEX_JSON, version=2),
    _modified(INDEX_JSON, console='x'),
    _modified(INDEX_JSON, console__id='11'),
    _modified(INDEX_JSON, created=None),
    _modified(INDEX_JSON, files={}),
    _modified(INDEX_JSON, files=[1]),
    _modified(INDEX_JSON, files__0__first='xyz'),
    _modified(INDEX_JSON, files__0__count=True),
    _modified(INDEX_JSON, files__0__name='../escape.json.zst'),
    _modified(INDEX_JSON, files__0__name='..'),
))
def test_invalid_index(data: bytes) -> None:
    '''Indexes not following the layout MUST raise InvalidSnapshot.'''
    with pytest.raises(InvalidSnapshot):
        SnapshotIndex.from_json(data)


@pytest.mark.parametrize('data', (
    b'\x28\xb5\x2f\xfd broken',
    b'[]',
    _modified(CHUNK_JSON, entries={}),
    _modified(CHUNK_JSON, entries=[1]),
    _modified(CHUNK_JSON, entries__0__md5='0'),
    _modified(CHUNK_JSON, entries__0__game=None),
    _modified(CHUNK_JSON, entries__0__game__id=True),
    _modified(CHUNK_JSON, entries__0__game__modified=1),
    _modified(CHUNK_JSON, entries__2__labels=[1]),
    _modified(CHUNK_JSON, entries__2__labels='x'),
))
def test_invalid_chunk(data: bytes) -> None:
    '''Chunks not following the layout MUST raise InvalidSnapshot.'''
    with pytest.raises(InvalidSnapshot):
        decode_chunk(data, 11)


def _entries(*hashes: int) -> tuple[SnapshotEntry, ...]:
    return Snapshot(console=CONSOLE, created='x', games=tuple(_game(i, f'{h:032x}') for i, h in enumerate(hashes))).entries()


def test_chunking() -> None:
    '''Chunks MUST hold at most ENTRIES_PER_FILE entries, keeping equal hashes together where they fit in one chunk.'''
    assert ENTRIES_PER_FILE == 100
    assert chunk_entries(()) == ()
    assert [len(chunk) for chunk in chunk_entries(_entries(*range(250)))] == [100, 100, 50]

    together = chunk_entries(_entries(*range(99), 99, 99))
    assert [len(chunk) for chunk in together] == [99, 2]

    oversized = chunk_entries(_entries(*range(50), *([50] * 120)))
    assert [len(chunk) for chunk in oversized] == [50, 100, 20]


def test_write_and_read(tmp_path: Path) -> None:
    '''Snapshots MUST be written as a directory named after the console ID, holding an index and chunks named after their lowest hash.'''
    games = tuple(_game(i, f'{i * 7:032x}', f'{i * 7 + 1:032x}') for i in range(1, 76))
    snapshot = Snapshot(console=CONSOLE, created='2026-01-01T00:00:00+00:00', games=(*games, _game(99)))
    directory = write_snapshot(snapshot, tmp_path)

    assert directory == tmp_path / '11'
    index = SnapshotIndex.from_json((directory / INDEX).read_bytes())
    assert [file.count for file in index.files] == [100, 50]
    assert [file.name for file in index.files] == [f'{index.files[0].first}.json.zst', f'{index.files[1].first}.json.zst']
    assert sorted(p.name for p in directory.iterdir()) == sorted((INDEX, *(file.name for file in index.files)))
    assert index.files[0].first == f'{7:032x}'
    assert read_snapshot(directory) == Snapshot(console=CONSOLE, created=snapshot.created, games=games)


def test_write_replaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Snapshots MUST replace existing snapshots, and failed writes MUST leave the existing snapshot and no other files behind.'''
    (tmp_path / '11').mkdir()
    (tmp_path / '11' / 'stale.json.zst').write_bytes(b'stale')

    directory = write_snapshot(SNAPSHOT, tmp_path)
    assert sorted(p.name for p in directory.iterdir()) == sorted((INDEX, f'{LOW}.json.zst'))
    assert sorted(p.name for p in tmp_path.iterdir()) == ['11']

    def fail(entries: object) -> bytes:
        raise OSError('disk full')

    monkeypatch.setattr(snapshot_module, 'encode_chunk', fail)

    with pytest.raises(OSError):
        write_snapshot(SNAPSHOT, tmp_path)

    assert sorted(p.name for p in tmp_path.iterdir()) == ['11']
    assert read_snapshot(directory).games[0].title == 'Game'


def _api(fake_api: FakeAPI) -> None:
    fake_api.responses[('API_GetConsoleIDs.php', None)] = [{'ID': 11, 'Name': 'Master System'}, {'ID': 4, 'Name': 'Game Boy'}]
    fake_api.responses[('API_GetGameList.php', '11')] = [
        {'ID': 1, 'Title': 'Game', 'ConsoleID': 11, 'NumAchievements': 2, 'Hashes': [HIGH.upper(), LOW]},
        {'ID': 2, 'Title': 'Bare', 'ConsoleID': 11, 'Hashes': []},
    ]
    fake_api.responses[('API_GetGameList.php', '4')] = []
    fake_api.responses[('API_GetGameList.php', '99')] = []
    fake_api.responses[('API_GetGameHashes.php', '1')] = {'Results': [
        {'MD5': LOW, 'Name': 'Game (Patched).sms', 'Labels': ['rapatches'], 'PatchUrl': 'https://example.invalid/p.zip'},
        {'MD5': MIDDLE, 'Name': 'Game (Linked).sms', 'Labels': [], 'PatchUrl': None},
    ]}


class _Clock:
    '''A fake clock for the rate limiter, advanced only by sleeping.'''
    __slots__ = ('now', 'sleeps')

    def __init__(self: _Clock) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def time(self: _Clock) -> float:
        return self.now

    def sleep(self: _Clock, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    '''Make prepare_dump() rate limit against a fake clock.'''
    fake = _Clock()
    monkeypatch.setattr(api, 'time', SimpleNamespace(monotonic=fake.time, sleep=fake.sleep))
    return fake


def test_prepare_dump(client: RetroAchievementsClient, fake_api: FakeAPI, clock: _Clock, tmp_path: Path) -> None:
    '''Dumps MUST write one snapshot per game system, making at most one request per second.'''
    _api(fake_api)
    root = tmp_path / 'ra'
    paths = prepare_dump(client, root, created=datetime(2026, 1, 1, 1, tzinfo=timezone(timedelta(hours=1))))

    assert paths == (root / '11', root / '4')
    snapshot = read_snapshot(paths[0])
    assert snapshot.created == '2026-01-01T00:00:00+00:00'
    assert snapshot.console == CONSOLE
    assert [(game.title, [h.md5 for h in game.hashes]) for game in snapshot.games] == [('Game', [LOW, HIGH])]
    assert read_snapshot(paths[1]).games == ()
    assert fake_api.requests[0] == ('API_GetConsoleIDs.php', {'a': '0', 'g': '1'})
    assert not any(endpoint == 'API_GetGameHashes.php' for endpoint, _ in fake_api.requests)
    assert clock.sleeps == [1.0, 1.0]


def test_prepare_dump_details(client: RetroAchievementsClient, fake_api: FakeAPI, clock: _Clock, tmp_path: Path) -> None:
    '''Dumps with hash details MUST merge the details of every game with hashes, and MAY cover chosen consoles.'''
    _api(fake_api)
    paths = prepare_dump(client, tmp_path, consoles=(11, 99), hash_details=True, achievements_only=True)

    assert paths == (tmp_path / '11', tmp_path / '99')
    game = read_snapshot(paths[0]).games[0]
    assert game.hashes == (
        GameHash(md5=LOW, name='Game (Patched).sms', labels=('rapatches',), patch_url='https://example.invalid/p.zip'),
        GameHash(md5=MIDDLE, name='Game (Linked).sms'),
        GameHash(md5=HIGH),
    )
    assert read_snapshot(paths[1]).console == Console(id=99, name='Console 99')
    assert fake_api.requests[0] == ('API_GetConsoleIDs.php', {'a': '0', 'g': '0'})
    assert ('API_GetGameList.php', {'i': '11', 'h': '1', 'f': '1'}) in fake_api.requests
    assert [params for endpoint, params in fake_api.requests if endpoint == 'API_GetGameHashes.php'] == [{'i': '1'}]
    assert datetime.fromisoformat(read_snapshot(paths[1]).created).tzinfo == UTC
    assert clock.sleeps == [1.0, 1.0, 1.0]


def test_write_and_read_snapshot_concurrent(tmp_path: Path) -> None:
    '''Concurrent write_snapshot and read_snapshot calls MUST NOT observe missing directories or leave temp directories.'''
    from threading import Barrier, Thread

    write_snapshot(SNAPSHOT, tmp_path)
    barrier = Barrier(4)
    errors: list[BaseException] = []

    def writer() -> None:
        barrier.wait()
        try:
            for _ in range(5):
                write_snapshot(SNAPSHOT, tmp_path)
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    def reader() -> None:
        barrier.wait()
        try:
            for _ in range(10):
                loaded = read_snapshot(tmp_path / '11')
                assert loaded.console == CONSOLE
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [Thread(target=writer), Thread(target=writer), Thread(target=reader), Thread(target=reader)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert [p.name for p in tmp_path.iterdir()] == ['11']
