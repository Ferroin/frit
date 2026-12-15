# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.retroachievements.snapshot.

   The snapshot layout is defined by frit, as documented in the module.'''

from typing import TYPE_CHECKING
lazy import json
lazy import logging

lazy from compression import zstd
lazy from datetime import UTC, datetime, timedelta, timezone
lazy from threading import Lock
lazy from types import SimpleNamespace

import pytest

from frit.core.dat.retroachievements.api import Console, Game, GameHash
from frit.core.dat.retroachievements.snapshot import (
    CHUNK_EXTENSION,
    ENTRIES_PER_FILE,
    INDEX,
    LOCK,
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
lazy from frit.core.dat.retroachievements import api, snapshot as snapshot_module
lazy from frit.core.threads import get_max_threads, set_max_threads

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Final

    from frit.core.dat.retroachievements.api import RetroAchievementsClient

    from .conftest import FakeAPI, PipelinedAPI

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


def test_index_lookup_unordered_ranges() -> None:
    '''Older indexes with ranges in arbitrary order MUST preserve the order of matching chunks.'''
    index = SnapshotIndex(console=CONSOLE, created='x', files=(
        IndexFile(name='a', first=MIDDLE, last=HIGH, count=1),
        IndexFile(name='b', first=LOW, last=MIDDLE, count=1),
    ))

    assert index.files_for(MIDDLE) == (0, 1)
    assert index.files_for(LOW) == (1,)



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


def _chunk_names(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if p.name.endswith(CHUNK_EXTENSION))


def test_write_and_read(tmp_path: Path) -> None:
    '''Snapshots MUST be written to a directory named after the console, with chunks named after their lowest hash and the write.'''
    games = tuple(_game(i, f'{i * 7:032x}', f'{i * 7 + 1:032x}') for i in range(1, 76))
    snapshot = Snapshot(console=CONSOLE, created='2026-01-01T00:00:00+00:00', games=(*games, _game(99)))
    directory = write_snapshot(snapshot, tmp_path)

    assert directory == tmp_path / '11'
    index = SnapshotIndex.from_json((directory / INDEX).read_bytes())
    assert [file.count for file in index.files] == [100, 50]
    tokens = {file.name.removesuffix(CHUNK_EXTENSION).split('.')[1] for file in index.files}
    assert len(tokens) == 1
    assert [file.name for file in index.files] == [f'{file.first}.{next(iter(tokens))}{CHUNK_EXTENSION}' for file in index.files]
    assert sorted(p.name for p in directory.iterdir()) == sorted((INDEX, LOCK, *(file.name for file in index.files)))
    assert index.files[0].first == f'{7:032x}'
    assert read_snapshot(directory) == Snapshot(console=CONSOLE, created=snapshot.created, games=games)


def test_write_replaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Snapshots MUST replace existing snapshots, and failed writes MUST leave the existing snapshot and no other files behind.'''
    (tmp_path / '11').mkdir()
    (tmp_path / '11' / 'stale.json.zst').write_bytes(b'stale')
    (tmp_path / '11' / 'notes.txt').write_bytes(b'kept')

    directory = write_snapshot(SNAPSHOT, tmp_path)
    names = _chunk_names(directory)
    assert len(names) == 1 and names[0].startswith(f'{LOW}.')
    assert (directory / 'notes.txt').exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ['11']

    def fail(entries: object) -> bytes:
        raise OSError('disk full')

    monkeypatch.setattr(snapshot_module, 'encode_chunk', fail)

    with pytest.raises(OSError):
        write_snapshot(SNAPSHOT, tmp_path)

    assert _chunk_names(directory) == names
    assert sorted(p.name for p in directory.iterdir()) == sorted((INDEX, LOCK, 'notes.txt', *names))
    assert read_snapshot(directory).games[0].title == 'Game'


def test_interruption_after_snapshot_publication(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An interruption immediately after publishing an index MUST keep its chunks readable.'''
    replace_file = snapshot_module.replace_file

    def interrupt(source: Path, target: Path) -> None:
        replace_file(source, target)
        raise KeyboardInterrupt

    monkeypatch.setattr(snapshot_module, 'replace_file', interrupt)
    with pytest.raises(KeyboardInterrupt):
        write_snapshot(SNAPSHOT, tmp_path)

    assert read_snapshot(tmp_path / '11').games[0].title == 'Game'


def test_write_keeps_previous_generation(tmp_path: Path) -> None:
    '''Snapshots opened before a write MUST still be readable after it, and their chunks MUST be deleted by the write after.'''
    from frit.core.dat.formats.ra_json import RetroAchievementsSnapshot

    directory = write_snapshot(SNAPSHOT, tmp_path)
    first = _chunk_names(directory)
    opened = RetroAchievementsSnapshot(directory / INDEX)

    renamed = Snapshot(console=CONSOLE, created='2026-02-01T00:00:00+00:00', games=(_game(1, LOW, HIGH),))
    write_snapshot(renamed, tmp_path)
    second = [name for name in _chunk_names(directory) if name not in first]
    assert len(second) == 1
    assert _chunk_names(directory) == sorted((*first, *second))
    # The snapshot opened before the write reads its chunks only now, and still gets those of its own index.
    assert opened[0].name == 'Game'
    assert read_snapshot(directory).games[0].title == 'Game 1'

    write_snapshot(SNAPSHOT, tmp_path)
    third = [name for name in _chunk_names(directory) if name not in second]
    assert len(third) == 1 and third[0] not in first
    assert _chunk_names(directory) == sorted((*second, *third))


def test_write_migrates_earlier_layout(tmp_path: Path) -> None:
    '''Chunks of snapshots written by earlier versions MUST be kept for one write, as for any previous snapshot.'''
    directory = tmp_path / '11'
    directory.mkdir()
    old_name = f'{LOW}{CHUNK_EXTENSION}'
    chunk = chunk_entries(SNAPSHOT.entries())[0]
    (directory / old_name).write_bytes(encode_chunk(chunk))
    index = SnapshotIndex(console=CONSOLE, created=SNAPSHOT.created, files=(
        IndexFile(name=old_name, first=chunk[0].hash.md5, last=chunk[-1].hash.md5, count=len(chunk)),
    ))
    (directory / INDEX).write_bytes(index.to_json())

    write_snapshot(SNAPSHOT, tmp_path)
    assert old_name in _chunk_names(directory)
    write_snapshot(SNAPSHOT, tmp_path)
    assert old_name not in _chunk_names(directory)
    assert len(_chunk_names(directory)) == 2


def test_write_logs_undeletable_chunks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''Chunks that cannot be deleted MUST be left in place with a warning, and deleted by a later write.'''
    from pathlib import Path

    directory = tmp_path / '11'
    directory.mkdir()
    (directory / 'stale.json.zst').write_bytes(b'stale')
    real_unlink = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == 'stale.json.zst':
            raise PermissionError('in use')

        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, 'unlink', unlink)
    write_snapshot(SNAPSHOT, tmp_path)
    assert (directory / 'stale.json.zst').exists()
    assert 'Could not delete unused snapshot chunk' in caplog.text

    monkeypatch.undo()
    write_snapshot(SNAPSHOT, tmp_path)
    assert not (directory / 'stale.json.zst').exists()


def test_read_snapshot_without_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Snapshots whose lock file cannot be opened MUST still be read.'''
    from frit.core.filelock import FileLock

    directory = write_snapshot(SNAPSHOT, tmp_path)

    def denied(self: FileLock, *, blocking: bool = True) -> bool:
        raise PermissionError('read-only')

    monkeypatch.setattr(FileLock, 'acquire', denied)
    assert read_snapshot(directory).games[0].title == 'Game'


def test_concurrent_writers_keep_their_chunks(tmp_path: Path) -> None:
    '''Concurrent writes MUST NOT delete the chunks of the index they leave in place.'''
    from threading import Barrier, Thread

    barrier = Barrier(4)
    errors: list[BaseException] = []

    def writer() -> None:
        barrier.wait()
        try:
            for _ in range(5):
                write_snapshot(SNAPSHOT, tmp_path)
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [Thread(target=writer) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    directory = tmp_path / '11'
    listed = {file.name for file in SnapshotIndex.from_json((directory / INDEX).read_bytes()).files}
    assert listed <= set(_chunk_names(directory))
    assert len(_chunk_names(directory)) == 2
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
    __slots__ = ('lock', 'now', 'sleeps')

    def __init__(self: _Clock) -> None:
        self.lock = Lock()
        self.now = 0.0
        self.sleeps: list[float] = []

    def time(self: _Clock) -> float:
        with self.lock:
            return self.now

    def sleep(self: _Clock, seconds: float) -> None:
        with self.lock:
            self.sleeps.append(seconds)
            self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    '''Make prepare_dump() rate limit against a fake clock.'''
    fake = _Clock()
    monkeypatch.setattr(api, 'time', SimpleNamespace(monotonic=fake.time, sleep=fake.sleep))
    return fake


def test_prepare_dump(client: RetroAchievementsClient, fake_api: FakeAPI, clock: _Clock, tmp_path: Path) -> None:
    '''Dumps MUST write one snapshot per game system and pace requests at four per second by default.'''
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
    assert clock.time() >= 0.5


def test_prepare_dump_details(client: RetroAchievementsClient, fake_api: FakeAPI, clock: _Clock, tmp_path: Path) -> None:
    '''Dumps with hash details MUST merge the details of every game with hashes, and MAY cover chosen consoles.'''
    _api(fake_api)
    paths = prepare_dump(client, tmp_path, consoles=(11, 99), hash_details=True, achievements_only=True, rate=2, concurrency=1)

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
    assert clock.sleeps == [0.5, 0.5, 0.5]


@pytest.mark.parametrize('concurrency, games, peak', ((None, 6, 4), (2, 3, 2), (8, 3, 3), (1, 3, 0)))
def test_prepare_dump_pipelined_requests(
    concurrency: int | None, games: int, peak: int, api_key: str, pipelined_api: PipelinedAPI, clock: _Clock, tmp_path: Path,
) -> None:
    '''Hash details MUST be pipelined within the request limit, without additional threads, while consoles are processed in order.'''
    pipelined_api.responses[('API_GetConsoleIDs.php', None)] = [{'ID': i, 'Name': f'Console {i}'} for i in range(2)]
    for i in range(2):
        pipelined_api.responses[('API_GetGameList.php', str(i))] = [
            {'ID': i * games + j, 'Title': f'Game {j}', 'Hashes': [LOW]} for j in range(games)
        ]
        for j in range(games):
            pipelined_api.responses[('API_GetGameHashes.php', str(i * games + j))] = {'Results': [{'MD5': LOW, 'Name': f'Name {j}'}]}

    previous = get_max_threads()
    set_max_threads(1)
    try:
        client = api.RetroAchievementsClient(api_key, transport=pipelined_api)
        if concurrency is None:
            paths = prepare_dump(client, tmp_path, hash_details=True)
        else:
            paths = prepare_dump(client, tmp_path, hash_details=True, concurrency=concurrency)
    finally:
        set_max_threads(previous)

    assert paths == tuple(tmp_path / str(i) for i in range(2))
    assert [game.hashes[0].name for game in read_snapshot(paths[0]).games] == [f'Name {j}' for j in range(games)]
    assert (pipelined_api.peak, pipelined_api.outstanding) == (peak, 0)
    assert pipelined_api.pipelines == (2 if peak else 0)
    assert [(endpoint, params['i']) for endpoint, params in pipelined_api.requests[1:]] == [
        request for i in range(2) for request in (
            ('API_GetGameList.php', str(i)), *(('API_GetGameHashes.php', str(i * games + j)) for j in range(games)),
        )
    ]
    assert clock.time() >= (len(pipelined_api.requests) - 1) / 4


def test_prepare_dump_resumes_after_interruption(
    client: RetroAchievementsClient, fake_api: FakeAPI, clock: _Clock, tmp_path: Path,
) -> None:
    '''A resumed dump MUST reuse the console list, published consoles, game lists, and saved hash details.'''
    _api(fake_api)
    other_games = [
        {'ID': 3, 'Title': 'First game', 'Hashes': [LOW]},
        {'ID': 4, 'Title': 'Second game', 'Hashes': [HIGH]},
    ]
    fake_api.responses[('API_GetGameList.php', '4')] = other_games
    fake_api.responses[('API_GetGameHashes.php', '3')] = {'Results': [{'MD5': LOW, 'Name': 'Saved details'}]}
    failing = ('API_GetGameHashes.php', '4')
    fake_api.responses[failing] = b'invalid JSON'
    created = datetime(2026, 1, 1, tzinfo=UTC)

    with pytest.raises(api.RetroAchievementsError, match='Invalid JSON'):
        prepare_dump(client, tmp_path, created=created, hash_details=True, concurrency=1)

    published = tmp_path / '11' / INDEX
    index_before = published.read_bytes()
    assert not (tmp_path / '4' / INDEX).exists()
    fake_api.requests.clear()
    fake_api.responses[failing] = {'Results': [{'MD5': HIGH, 'Name': 'Fetched on retry'}]}

    events: list[tuple[str, int | None, int, int | None]] = []

    class Observer:
        __slots__ = ()

        def consoles(self: Observer, handled: int, total: int, finished: Console | None = None) -> None:
            events.append(('consoles', finished.id if finished is not None else None, handled, total))

        def games(self: Observer, console: Console, handled: int, total: int | None) -> None:
            events.append(('games', console.id, handled, total))

    paths = prepare_dump(client, tmp_path, created=created, hash_details=True, concurrency=1, rate=2, observer=Observer())
    assert events == [
        ('consoles', None, 1, 2), ('games', 4, 0, None), ('games', 4, 0, 2),
        ('games', 4, 1, 2), ('games', 4, 2, 2), ('consoles', 4, 2, 2),
    ]
    assert paths == (tmp_path / '11', tmp_path / '4')
    assert published.read_bytes() == index_before
    assert fake_api.requests == [('API_GetGameHashes.php', {'i': '4'})]
    resumed = read_snapshot(paths[1])
    assert resumed.created == created.isoformat()
    assert tuple(game.hashes[0].name for game in resumed.games) == ('Saved details', 'Fetched on retry')

    fake_api.requests.clear()
    fake_api.responses[('API_GetGameList.php', '4')] = other_games[:1]
    fake_api.responses[('API_GetGameHashes.php', '3')] = {'Results': [{'MD5': LOW, 'Name': 'Changed details'}]}
    prepare_dump(client, tmp_path, created=created, hash_details=True, concurrency=1)
    fresh = read_snapshot(paths[1])
    assert tuple(game.hashes[0].name for game in fresh.games) == ('Changed details',)
    assert fake_api.requests[0][0] == 'API_GetConsoleIDs.php'


def test_prepare_dump_resumes_pipelined_hash_requests(
    api_key: str, pipelined_api: PipelinedAPI, clock: _Clock, tmp_path: Path,
) -> None:
    '''A failed pipelined request MUST preserve the responses read before it, and abandon the requests after it.'''
    _api(pipelined_api)
    pipelined_api.responses[('API_GetGameList.php', '11')] = [
        {'ID': i, 'Title': f'Game {i}', 'Hashes': [HIGH]} for i in range(1, 5)
    ]
    for i in range(1, 5):
        pipelined_api.responses[('API_GetGameHashes.php', str(i))] = {'Results': [{'MD5': HIGH, 'Name': f'Fetched {i}'}]}
    pipelined_api.fail = lambda path: KeyboardInterrupt() if 'i=2&' in path else None
    client = api.RetroAchievementsClient(api_key, transport=pipelined_api)

    with pytest.raises(KeyboardInterrupt):
        prepare_dump(client, tmp_path, consoles=(11,), hash_details=True, concurrency=3)
    # The request for the fourth game is started once the first response is read, before the second fails.
    assert [params['i'] for endpoint, params in pipelined_api.requests if endpoint == 'API_GetGameHashes.php'] == ['1', '2', '3', '4']
    assert (pipelined_api.outstanding, pipelined_api.open) == (2, False)

    pipelined_api.fail = lambda path: None
    pipelined_api.requests.clear()
    paths = prepare_dump(client, tmp_path, consoles=(11,), hash_details=True, concurrency=3)

    assert pipelined_api.requests == [('API_GetGameHashes.php', {'i': str(i)}) for i in range(2, 5)]
    assert [game.hashes[0].name for game in read_snapshot(paths[0]).games] == [f'Fetched {i}' for i in range(1, 5)]


def test_prepare_dump_retries_rate_limited_game_list(
    api_key: str, fake_api: FakeAPI, clock: _Clock, tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    '''A dump MUST retry rate-limited API requests before recording the response and publishing its snapshot.'''
    _api(fake_api)
    attempts = []

    def transport(path: str, headers: Mapping[str, str]) -> bytes:
        if path.startswith('/API/API_GetGameList.php'):
            attempts.append(clock.time())
            if len(attempts) == 1:
                raise api._RateLimited('2')
        return fake_api(path, headers)

    client = api.RetroAchievementsClient(api_key, transport=transport)
    with caplog.at_level(logging.INFO, logger=api.__name__):
        paths = prepare_dump(client, tmp_path, consoles=(11,), concurrency=1)

    assert attempts == [0.25, 2.25]
    assert caplog.record_tuples == [(api.__name__, logging.INFO, 'RetroAchievements returned HTTP status 429 Too Many Requests')]
    assert read_snapshot(paths[0]).console == CONSOLE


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


def test_active_consoles_and_dump_progress_edge_cases(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    '''Cover active_consoles() edge cases, invalid dump progress, and index digest mismatch.'''
    import logging

    from typing import Any, cast

    from frit.core.dat.retroachievements.api import Console
    from frit.core.dat.retroachievements.snapshot import ACTIVE_CONSOLES, INDEX, InvalidSnapshot, _DumpProgress, active_consoles

    # Missing active consoles file -> None
    assert active_consoles(tmp_path) is None

    # Invalid JSON -> InvalidSnapshot
    (tmp_path / ACTIVE_CONSOLES).write_bytes(b'{bad json')
    with pytest.raises(InvalidSnapshot):
        active_consoles(tmp_path)

    # Non-list or negative int -> InvalidSnapshot
    (tmp_path / ACTIVE_CONSOLES).write_text('{"a": 1}', encoding='utf-8')
    with pytest.raises(InvalidSnapshot):
        active_consoles(tmp_path)

    (tmp_path / ACTIVE_CONSOLES).write_text('[-1]', encoding='utf-8')
    with pytest.raises(InvalidSnapshot):
        active_consoles(tmp_path)

    # Valid list -> sorted deduplicated tuple
    (tmp_path / ACTIVE_CONSOLES).write_text('[11, 1, 11]', encoding='utf-8')
    assert active_consoles(tmp_path) == (1, 11)

    # Invalid dump progress file is ignored with a warning
    progress = _DumpProgress(tmp_path, (11,), (False, False), None)
    (progress.directory / 'test.json').write_bytes(b'{not valid json')
    with caplog.at_level(logging.WARNING):
        assert progress.load('test.json', lambda x: cast(Any, x)) is None
    assert any('Ignoring invalid RetroAchievements dump progress' in rec.message for rec in caplog.records)

    # published() returns False on index digest mismatch
    console_dir = tmp_path / '11'
    console_dir.mkdir()
    (console_dir / INDEX).write_bytes(b'{}')
    (progress.directory / '11.published').write_bytes(b'\x00' * 32)
    assert not progress.published(Console(id=11, name='Master System'), tmp_path)

