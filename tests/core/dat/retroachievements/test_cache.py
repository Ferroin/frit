# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the managed RetroAchievements SQLite cache.'''

from contextlib import closing
from typing import TYPE_CHECKING, Final
lazy import json
lazy import sqlite3

lazy from types import SimpleNamespace
lazy from urllib.parse import parse_qs, urlsplit

import pytest

lazy from frit.core.dat.databases.retroachievements import RetroAchievementsDatabaseConfig, RetroAchievementsDatabasePlugin
lazy from frit.core.dat.retroachievements import api, cache as cache_module
lazy from frit.core.dat.retroachievements.api import HTTPReply, RetroAchievementsClient, RetroAchievementsError
lazy from frit.core.dat.retroachievements.cache import RetroAchievementsCache

if TYPE_CHECKING:
    from pathlib import Path

    from ..conftest import HTTPServerStub

_MODIFIED: Final = 'Sat, 05 Dec 2026 12:00:00 GMT'
_HASH: Final = 'a' * 32


def _game(identifier: int) -> dict[str, object]:
    return {'ID': identifier, 'Title': f'Game {identifier}', 'Hashes': [_HASH]}


def test_paginated_revalidation(http_server: HTTPServerStub, tmp_path: Path) -> None:
    '''Each page has its own validator and an interrupted refresh preserves the preceding inventory.'''
    pytest.importorskip('niquests')
    remote = RetroAchievementsClient('synthetic', transport=api._https_transport(5, base_url=http_server.url))
    cache = RetroAchievementsCache(tmp_path, lambda: remote)
    first = json.dumps([_game(i) for i in range(1, 1001)]).encode()
    second = json.dumps([_game(1001)]).encode()
    headers: dict[str, str | None] = {'Last-Modified': _MODIFIED}
    http_server.responses[:] = [(200, headers, first), (200, headers, second)]
    assert cache.ensure_inventory(11)
    assert [game.id for game in cache.games(11, _HASH)] == list(range(1, 1002))
    assert [parse_qs(urlsplit(path).query)['o'] for _, path, _ in http_server.requests] == [['0'], ['1000']]
    assert all(parse_qs(urlsplit(path).query)['c'] == ['1000'] for _, path, _ in http_server.requests)

    http_server.responses[:] = [(304, {}, b''), (304, {}, b'')]
    assert cache.ensure_inventory(11, force=True)
    assert [headers['If-Modified-Since'] for _, _, headers in http_server.requests[-2:]] == [_MODIFIED, _MODIFIED]

    replacement = json.dumps([_game(i) for i in range(2, 1002)]).encode()
    http_server.responses[:] = [(200, headers, replacement), (503, {}, b'')]
    with pytest.raises(RetroAchievementsError, match='503'):
        cache.ensure_inventory(11, force=True)
    assert 'If-Modified-Since' not in http_server.requests[-1][2]
    assert cache.games(11)[0].id == 1

    http_server.responses[:] = [(200, headers, replacement), (200, headers, b'[]')]
    assert cache.ensure_inventory(11, force=True)
    assert len(cache.games(11)) == 1000
    assert cache.games(11)[0].id == 2


def test_response_lifetimes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Header lifetimes, endpoint defaults and the configured cap control when entries expire.'''
    now = 1000
    monkeypatch.setattr(cache_module, 'time', SimpleNamespace(time=lambda: now))
    calls: list[str] = []

    def request(self: RetroAchievementsClient, endpoint: str, **params: object) -> tuple[HTTPReply, object]:
        calls.append(endpoint)
        match endpoint:
            case 'API_GetConsoleIDs.php':
                return HTTPReply(body=b''), [{'ID': 11, 'Name': 'Master System'}]
            case 'API_GetGameList.php':
                return HTTPReply(body=b'', cache_control='private, max-age=30', age='10'), [_game(42)]
            case _:
                return HTTPReply(body=b''), {'Results': [{'MD5': _HASH}]}

    monkeypatch.setattr(RetroAchievementsClient, 'request_cached', request)
    client = RetroAchievementsClient('synthetic', transport=lambda path, headers: b'')
    cache = RetroAchievementsCache(tmp_path, lambda: client)
    cache.consoles()
    cache.games(11)
    cache.details(11, 42)
    calls.clear()

    now += 19
    assert not cache.ensure_inventory(11)
    now += 1
    assert cache.ensure_inventory(11)
    now = 1000 + 24 * 60 * 60
    cache.consoles()
    cache.details(11, 42)
    now = 1000 + 7 * 24 * 60 * 60
    cache.consoles()
    assert calls == ['API_GetGameList.php', 'API_GetGameHashes.php', 'API_GetConsoleIDs.php']

    capped = RetroAchievementsCache(tmp_path, lambda: client, max_cache_ttl_seconds=5)
    now += 5
    capped.consoles()
    assert calls[-2:] == ['API_GetConsoleIDs.php', 'API_GetConsoleIDs.php']


@pytest.mark.usefixtures('stub_ra_transport')
def test_parse_compacts_fresh_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Parsing checks free pages even when the inventory needs no additional HTTP requests.'''
    plugin = RetroAchievementsDatabasePlugin(RetroAchievementsDatabaseConfig(state_dir=tmp_path, consoles=(11,), api_key='synthetic'))
    calls: list[str] = []

    def request(self: RetroAchievementsClient, endpoint: str, **params: object) -> tuple[HTTPReply, object]:
        calls.append(endpoint)
        return HTTPReply(body=b''), [_game(42)]

    monkeypatch.setattr(RetroAchievementsClient, 'request_cached', request)
    assert plugin.populate().updated
    cache = plugin.cache()
    with cache._writer('11') as db, db:
        db.execute('CREATE TABLE padding (data BLOB)')
        db.execute('INSERT INTO padding VALUES (zeroblob(262144))')
        db.execute('DROP TABLE padding')
    with closing(sqlite3.connect(cache.root / '11.sqlite3')) as db:
        (total,) = db.execute('PRAGMA page_count').fetchone()
        (free,) = db.execute('PRAGMA freelist_count').fetchone()
        assert 10 * free >= total > 0
        assert not plugin.populate().updated
        assert db.execute('PRAGMA freelist_count').fetchone() == (0,)
    assert calls == ['API_GetGameList.php']
    assert cache.games(11)[0].id == 42
