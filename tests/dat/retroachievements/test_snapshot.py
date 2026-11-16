# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.dat.retroachievements.snapshot.

   The snapshot layout is defined by frit, as documented in the module.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'compression.zstd',
    'datetime',
    'frit.dat.retroachievements.api',
    'frit.dat.retroachievements.snapshot',
    'json',
    'pytest',
    'typing',
)

import json

from compression import zstd
from datetime import UTC, datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pytest

from frit.dat.retroachievements.api import Console, Game, GameHash
from frit.dat.retroachievements.snapshot import InvalidSnapshot, Snapshot, prepare_dump, snapshot_name, write_snapshot

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.dat.retroachievements.api import RetroAchievementsClient

    from .conftest import FakeAPI

SNAPSHOT: Final = Snapshot(
    console=Console(id=11, name='Master System'),
    created='2026-01-01T00:00:00+00:00',
    games=(
        Game(
            id=1, title='Game', console_id=11, achievements=2, leaderboards=1, points=10, modified='2025-12-31 23:59:59',
            hashes=(GameHash(md5='aa', name='Game.sms', labels=('nointro',), patch_url='https://example.invalid/p.zip'), GameHash(md5='bb')),
        ),
        Game(id=2, title='Bare', console_id=11),
    ),
)

JSON: Final = (
    '{"format":"frit-ra-json","version":1,"created":"2026-01-01T00:00:00+00:00","console":{"id":11,"name":"Master System"},'
    '"games":[{"id":1,"title":"Game","achievements":2,"leaderboards":1,"points":10,"modified":"2025-12-31 23:59:59","hashes":'
    '[{"md5":"aa","name":"Game.sms","labels":["nointro"],"patch_url":"https://example.invalid/p.zip"},{"md5":"bb"}]},'
    '{"id":2,"title":"Bare","achievements":0,"leaderboards":0,"points":0,"hashes":[]}]}'
)


def test_encode() -> None:
    '''Snapshots MUST be encoded as minified JSON, leaving out unknown optional fields, and compressed with zstd.'''
    assert SNAPSHOT.to_json().decode('utf-8') == JSON
    assert zstd.decompress(SNAPSHOT.to_bytes()).decode('utf-8') == JSON


def test_decode() -> None:
    '''Snapshots MUST decode to what was encoded.'''
    assert Snapshot.from_json(JSON.encode('utf-8')) == SNAPSHOT
    assert Snapshot.from_bytes(SNAPSHOT.to_bytes()) == SNAPSHOT
    assert Snapshot.from_json(JSON.replace('"aa"', '"AA"').encode('utf-8')) == SNAPSHOT


def _modified(**changes: object) -> bytes:
    value = json.loads(JSON)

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
    _modified(format='other'),
    _modified(version=2),
    _modified(console='x'),
    _modified(console__id='11'),
    _modified(created=None),
    _modified(games={}),
    _modified(games=[1]),
    _modified(games__0__id=True),
    _modified(games__0__modified=1),
    _modified(games__0__hashes__0__labels=[1]),
    _modified(games__0__hashes__0__labels='x'),
    _modified(games__0__hashes__0__md5=None),
    _modified(games__0__hashes=[1]),
))
def test_invalid(data: bytes) -> None:
    '''Data not following the snapshot layout MUST raise InvalidSnapshot.'''
    with pytest.raises(InvalidSnapshot):
        Snapshot.from_json(data)


def test_invalid_compression() -> None:
    '''Data that is not zstd-compressed MUST raise InvalidSnapshot.'''
    with pytest.raises(InvalidSnapshot):
        Snapshot.from_bytes(JSON.encode('utf-8'))


def test_snapshot_name() -> None:
    '''Snapshot file names MUST hold the console ID and name, without characters unsafe in file names.'''
    assert snapshot_name(Console(id=7, name='NES/Famicom')) == '007 - NES_Famicom.json.zst'
    assert snapshot_name(Console(id=100, name='Hubs: "?"')) == '100 - Hubs_ ___.json.zst'


def test_write_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Snapshots MUST replace existing files, and failed writes MUST leave no files behind.'''
    path = tmp_path / '011 - Master System.json.zst'
    path.write_bytes(b'old')

    assert write_snapshot(SNAPSHOT, tmp_path) == path
    assert Snapshot.from_bytes(path.read_bytes()) == SNAPSHOT

    def fail(self: Snapshot) -> bytes:
        raise OSError('disk full')

    monkeypatch.setattr(Snapshot, 'to_bytes', fail)

    with pytest.raises(OSError):
        write_snapshot(SNAPSHOT, tmp_path)

    assert sorted(p.name for p in tmp_path.iterdir()) == [path.name]


def _api(fake_api: FakeAPI) -> None:
    fake_api.responses[('API_GetConsoleIDs.php', None)] = [{'ID': 11, 'Name': 'Master System'}, {'ID': 4, 'Name': 'Game Boy'}]
    fake_api.responses[('API_GetGameList.php', '11')] = [
        {'ID': 1, 'Title': 'Game', 'ConsoleID': 11, 'NumAchievements': 2, 'Hashes': ['AA', 'bb']},
        {'ID': 2, 'Title': 'Bare', 'ConsoleID': 11, 'Hashes': []},
    ]
    fake_api.responses[('API_GetGameList.php', '4')] = []
    fake_api.responses[('API_GetGameList.php', '99')] = []
    fake_api.responses[('API_GetGameHashes.php', '1')] = {'Results': [
        {'MD5': 'bb', 'Name': 'Game (Patched).sms', 'Labels': ['rapatches'], 'PatchUrl': 'https://example.invalid/p.zip'},
        {'MD5': 'cc', 'Name': 'Game (Linked).sms', 'Labels': [], 'PatchUrl': None},
    ]}


def test_prepare_dump(client: RetroAchievementsClient, fake_api: FakeAPI, tmp_path: Path) -> None:
    '''Dumps MUST write one snapshot per game system, with the games and hashes from the API.'''
    _api(fake_api)
    directory = tmp_path / 'ra'
    paths = prepare_dump(client, directory, created=datetime(2026, 1, 1, 1, tzinfo=timezone(timedelta(hours=1))))

    assert paths == (directory / '011 - Master System.json.zst', directory / '004 - Game Boy.json.zst')
    snapshot = Snapshot.from_bytes(paths[0].read_bytes())
    assert snapshot.created == '2026-01-01T00:00:00+00:00'
    assert snapshot.console == Console(id=11, name='Master System')
    assert [(game.title, [h.md5 for h in game.hashes]) for game in snapshot.games] == [('Game', ['aa', 'bb']), ('Bare', [])]
    assert fake_api.requests[0] == ('API_GetConsoleIDs.php', {'a': '0', 'g': '1'})
    assert not any(endpoint == 'API_GetGameHashes.php' for endpoint, _ in fake_api.requests)


def test_prepare_dump_details(client: RetroAchievementsClient, fake_api: FakeAPI, tmp_path: Path) -> None:
    '''Dumps with hash details MUST merge the details of every game with hashes, and MAY cover chosen consoles.'''
    _api(fake_api)
    paths = prepare_dump(client, tmp_path, consoles=(11, 99), hash_details=True, achievements_only=True)

    assert [path.name for path in paths] == ['011 - Master System.json.zst', '099 - Console 99.json.zst']
    game = Snapshot.from_bytes(paths[0].read_bytes()).games[0]
    assert game.hashes == (
        GameHash(md5='aa'),
        GameHash(md5='bb', name='Game (Patched).sms', labels=('rapatches',), patch_url='https://example.invalid/p.zip'),
        GameHash(md5='cc', name='Game (Linked).sms'),
    )
    assert fake_api.requests[0] == ('API_GetConsoleIDs.php', {'a': '0', 'g': '0'})
    assert ('API_GetGameList.php', {'i': '11', 'h': '1', 'f': '1'}) in fake_api.requests
    assert [params for endpoint, params in fake_api.requests if endpoint == 'API_GetGameHashes.php'] == [{'i': '1'}]
    assert datetime.fromisoformat(Snapshot.from_bytes(paths[1].read_bytes()).created).tzinfo == UTC
