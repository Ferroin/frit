# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.dat.retroachievements.api.

   Responses follow the examples in the RetroAchievements web API
   documentation for `API_GetConsoleIDs.php`, `API_GetGameList.php`, and
   `API_GetGameHashes.php` (https://api-docs.retroachievements.org/).'''

from typing import TYPE_CHECKING
lazy from types import SimpleNamespace

import pytest

lazy from frit.core.version import VERSION
lazy from frit.dat.retroachievements import api, lookup
lazy from frit.dat.retroachievements.api import Console, Game, GameHash, RateLimiter, RetroAchievementsClient, RetroAchievementsError

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final, Self

    from frit.dat.retroachievements.api import Transport

    from .conftest import FakeAPI
    from ..conftest import HTTPServerStub

GAME_LIST: Final = [
    {
        'Title': 'Advanced Busterhawk: Gley Lancer',
        'ID': 3684,
        'ConsoleID': 1,
        'ConsoleName': 'Mega Drive',
        'ImageIcon': '/Images/024294.png',
        'NumAchievements': 29,
        'NumLeaderboards': 0,
        'Points': 300,
        'DateModified': '2023-10-31 19:10:17',
        'ForumTopicID': 4964,
        'Hashes': ['3D7F3C22A9A5DB9D43C2A1F3A5D6D1B5', 'b6d0d0f48a8a8fbf5d0f7b5d1f8c2d6e'],  # pragma: allowlist secret
    },
    {'Title': 'No Hashes', 'ID': 1, 'ConsoleID': 1},
]

GAME_HASHES: Final = {
    'Results': [
        {
            'MD5': '1B1D9AC862C387367E904036114C4825',  # pragma: allowlist secret
            'Name': 'Sonic The Hedgehog (USA, Europe).md',
            'Labels': ['nointro', 'rapatches'],
            'PatchUrl': 'https://github.com/RetroAchievements/RAPatches/raw/main/MD/Translation/Patch.zip',
        },
        {'MD5': '51ad4b7ba0d64fd9d55cd0f2ad16b1e2', 'Name': '', 'Labels': None, 'PatchUrl': None},  # pragma: allowlist secret
    ],
}


def test_request(client: RetroAchievementsClient, fake_api: FakeAPI) -> None:
    '''Requests MUST pass the API key and parameters, identify frit as the user agent, and decode the JSON response.'''
    fake_api.responses[('API_GetGameHashes.php', '7')] = GAME_HASHES

    assert client.request('API_GetGameHashes.php', i=7) == GAME_HASHES
    assert fake_api.requests == [('API_GetGameHashes.php', {'i': '7'})]
    assert fake_api.headers == {'User-Agent': f'frit/{VERSION}', 'Accept': 'application/json'}


def test_request_invalid_json(client: RetroAchievementsClient, fake_api: FakeAPI) -> None:
    '''Responses that are not JSON MUST raise RetroAchievementsError.'''
    fake_api.responses[('API_GetConsoleIDs.php', None)] = b'<html>'

    with pytest.raises(RetroAchievementsError):
        client.request('API_GetConsoleIDs.php')


def test_client_key(api_key: str) -> None:
    '''Clients MUST require an API key, and MUST NOT show it in their representation.'''
    with pytest.raises(ValueError):
        RetroAchievementsClient('')

    assert api_key not in repr(RetroAchievementsClient(api_key))


def test_consoles(client: RetroAchievementsClient, fake_api: FakeAPI) -> None:
    '''Consoles MUST be read from API_GetConsoleIDs.php, requesting only game systems by default.'''
    fake_api.responses[('API_GetConsoleIDs.php', None)] = [
        {'ID': 1, 'Name': 'Mega Drive', 'IconURL': 'https://static.retroachievements.org/assets/images/system/md.png', 'Active': True,
         'IsGameSystem': True},
        {'ID': 100, 'Name': 'Hubs', 'Active': False, 'IsGameSystem': False},
        {'ID': 2, 'Name': 'Nintendo 64'},
    ]

    assert client.consoles() == (
        Console(id=1, name='Mega Drive'),
        Console(id=100, name='Hubs', active=False, game_system=False),
        Console(id=2, name='Nintendo 64'),
    )
    assert client.consoles(active_only=True, game_systems_only=False) == client.consoles()
    assert [params for _, params in fake_api.requests] == [{'a': '0', 'g': '1'}, {'a': '1', 'g': '0'}, {'a': '0', 'g': '1'}]
    assert Console(id=1, name='Mega Drive').info == {'id': 1, 'name': 'Mega Drive', 'active': True, 'game_system': True}


def test_games(client: RetroAchievementsClient, fake_api: FakeAPI) -> None:
    '''Games MUST be read from API_GetGameList.php with their hashes, lowercased.'''
    fake_api.responses[('API_GetGameList.php', '1')] = GAME_LIST
    games = client.games(1, achievements_only=True)

    assert fake_api.requests == [('API_GetGameList.php', {'i': '1', 'h': '1', 'f': '1'})]
    assert games == (
        Game(
            id=3684, title='Advanced Busterhawk: Gley Lancer', console_id=1, achievements=29, leaderboards=0, points=300,
            modified='2023-10-31 19:10:17',
            hashes=(GameHash(md5='3d7f3c22a9a5db9d43c2a1f3a5d6d1b5'), GameHash(md5='b6d0d0f48a8a8fbf5d0f7b5d1f8c2d6e')),  # pragma: allowlist secret
        ),
        Game(id=1, title='No Hashes', console_id=1),
    )
    assert games[0].info['hashes'] == tuple(h.info for h in games[0].hashes)
    assert client.games(1) == games
    assert fake_api.requests[-1][1]['f'] == '0'


def test_game_hashes(client: RetroAchievementsClient, fake_api: FakeAPI) -> None:
    '''Hash details MUST be read from API_GetGameHashes.php, with empty values treated as missing.'''
    fake_api.responses[('API_GetGameHashes.php', '1')] = GAME_HASHES

    assert client.game_hashes(1) == (
        GameHash(
            md5='1b1d9ac862c387367e904036114c4825',  # pragma: allowlist secret
            name='Sonic The Hedgehog (USA, Europe).md',
            labels=('nointro', 'rapatches'),
            patch_url='https://github.com/RetroAchievements/RAPatches/raw/main/MD/Translation/Patch.zip',
        ),
        GameHash(md5='51ad4b7ba0d64fd9d55cd0f2ad16b1e2'),  # pragma: allowlist secret
    )


@pytest.mark.parametrize('endpoint, response', (
    ('API_GetConsoleIDs.php', {'ID': 1}),
    ('API_GetConsoleIDs.php', [1]),
    ('API_GetConsoleIDs.php', [{'ID': '1', 'Name': 'x'}]),
    ('API_GetConsoleIDs.php', [{'ID': True, 'Name': 'x'}]),
    ('API_GetConsoleIDs.php', [{'Name': 'x'}]),
    ('API_GetGameList.php', [{'ID': 1, 'Title': 'x', 'Hashes': 'abc'}]),
    ('API_GetGameList.php', [{'ID': 1, 'Title': 'x', 'Hashes': [1]}]),
    ('API_GetGameHashes.php', [{'MD5': 'abc'}]),
    ('API_GetGameHashes.php', {'Results': [{'MD5': None}]}),
))
def test_unexpected_responses(endpoint: str, response: object, client: RetroAchievementsClient, fake_api: FakeAPI) -> None:
    '''Responses that do not have the documented structure MUST raise RetroAchievementsError.'''
    fake_api.responses[(endpoint, None if endpoint == 'API_GetConsoleIDs.php' else '1')] = response

    with pytest.raises(RetroAchievementsError):
        match endpoint:
            case 'API_GetConsoleIDs.php':
                client.consoles()
            case 'API_GetGameList.php':
                client.games(1)
            case _:
                client.game_hashes(1)


class _Clock:
    '''A fake clock, recording the time at which each request through a default transport starts.'''
    __slots__ = ('now', 'sleeps', 'starts')

    def __init__(self: Self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []
        self.starts: list[float] = []

    def sleep(self: Self, delay: float) -> None:
        self.sleeps.append(delay)
        self.now += delay


@pytest.fixture
def clock(http_server: HTTPServerStub, monkeypatch: pytest.MonkeyPatch) -> _Clock:
    '''Make default transports send requests to `http_server`, recording their start times on the returned clock.'''
    fake = _Clock()
    make = api._https_transport

    def transport(timeout: float) -> Transport:
        real = make(timeout, base_url=http_server.url)

        def timed(path: str, headers: Mapping[str, str]) -> bytes:
            fake.starts.append(fake.now)
            return real(path, headers)

        return timed

    monkeypatch.setattr(api, '_https_transport', transport)
    monkeypatch.setattr(api, 'time', SimpleNamespace(time=lambda: fake.now, sleep=fake.sleep))
    return fake


def test_https_transport(api_key: str, http_server: HTTPServerStub) -> None:
    '''The default transport MUST make HTTPS GET requests to the API host, and report failures without the API key.'''
    assert api._https_transport.__kwdefaults__ == {'base_url': 'https://retroachievements.org'}
    client = RetroAchievementsClient(api_key, transport=api._https_transport(5.0, base_url=http_server.url))

    http_server.responses[:] = [(200, {}, b'[]'), (200, {}, b'')]
    assert client.consoles() == ()
    method, target, headers = http_server.requests[0]
    assert method == 'GET'
    assert target.startswith('/API/API_GetConsoleIDs.php?')
    assert (headers['User-Agent'], headers['Accept']) == (f'frit/{VERSION}', 'application/json')
    with pytest.raises(RetroAchievementsError, match='Invalid JSON'):
        client.consoles()

    http_server.responses[:] = [(401, {}, b'{}'), (302, {'Location': '/elsewhere'}, b'')]
    for status in (401, 302):
        with pytest.raises(RetroAchievementsError, match=f'HTTP status {status}') as info:
            client.consoles()
        assert api_key not in str(info.value)
    assert len(http_server.requests) == 4

    unreachable = api._https_transport(5.0, base_url=http_server.closed_url)
    client = RetroAchievementsClient(api_key, transport=unreachable)
    with pytest.raises(RetroAchievementsError, match='Request to RetroAchievements failed') as info:
        client.consoles()
    assert api_key not in str(info.value)
    assert info.value.__suppress_context__
    with pytest.raises(RetroAchievementsError, match='/API/API_GetConsoleIDs.php'):
        unreachable('/API/API_GetConsoleIDs.php', {})


@pytest.mark.parametrize(('header', 'starts'), (
    ('2', (0.0, 2.0, 4.0)),
    ('Thu, 01 Jan 1970 00:00:03 GMT', (0.0, 3.0, 3.25)),
    ('0', (0.0, 0.25, 0.5)),
    ('invalid', (0.0, 1.0, 3.0)),
))
def test_live_429_retry(
    header: str, starts: tuple[float, ...], api_key: str, http_server: HTTPServerStub, clock: _Clock, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Live requests MUST honor Retry-After and pace each retry through the same limiter.'''
    http_server.responses[:] = [(429, {'Retry-After': header}, b''), (429, {'Retry-After': header}, b''), (200, {}, b'[]')]
    limiter = RateLimiter(clock=lambda: clock.now, sleep=clock.sleep)
    monkeypatch.setattr(lookup, '_RATE_LIMITER', limiter)

    assert lookup.client(api_key).consoles() == ()
    assert tuple(clock.starts) == starts


@pytest.mark.parametrize('limited', (False, True))
def test_429_retry_exhaustion(limited: bool, api_key: str, http_server: HTTPServerStub, clock: _Clock) -> None:
    '''Repeated HTTP 429s MUST stop after five retries and keep the shared cooldown for other clients.'''
    http_server.responses[:] = [(429, {}, b'') for _ in range(6)]
    limiter = RateLimiter(clock=lambda: clock.now, sleep=clock.sleep)
    client = RetroAchievementsClient(api_key)
    if limited:
        client = client.with_limiter(limiter).with_limiter(limiter)

    with pytest.raises(RetroAchievementsError, match='HTTP status 429') as info:
        client.consoles()

    assert api_key not in str(info.value)
    assert len(clock.starts) == 6
    assert clock.sleeps == [1, 2, 4, 8, 16]
    if limited:
        http_server.responses[:] = [(200, {}, b'[]')]
        assert RetroAchievementsClient(api_key).with_limiter(limiter).consoles() == ()
        assert clock.sleeps[-1] == 32


def test_rate_limiter() -> None:
    '''Rate limiters MUST space request starts by the interval, and reject invalid limits.'''
    now = [0.0]
    sleeps: list[float] = []
    calls: list[str] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    def transport(path: str, headers: Mapping[str, str]) -> bytes:
        calls.append(path)
        return b''

    limited = RateLimiter(2.0, 2, clock=lambda: now[0], sleep=sleep).wrap(transport)

    for _ in range(3):
        limited('/API/x', {})

    now[0] += 5.0
    limited('/API/x', {})

    assert calls == ['/API/x'] * 4
    assert sleeps == [0.5, 0.5]

    for rate, concurrency in ((0.0, 1), (65.0, 1), (float('nan'), 1), (1.0, 0), (1.0, True)):
        with pytest.raises(ValueError):
            RateLimiter(rate, concurrency)

    assert RateLimiter(1.0) is not None


def test_limited_client(client: RetroAchievementsClient, fake_api: FakeAPI) -> None:
    '''Limited clients MUST make requests through the transport of the original client.'''
    fake_api.responses[('API_GetConsoleIDs.php', None)] = []

    assert client.limited().consoles() == ()
    assert fake_api.requests == [('API_GetConsoleIDs.php', {'a': '0', 'g': '1'})]


def test_rate_limiter_spaces_requests_after_late_wakeup() -> None:
    '''The limiter MUST base the next request's admission time on when the previous wait actually ended.'''
    now = 0.0
    starts = []

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds + 1.0

    def transport(path: str, headers: Mapping[str, str]) -> bytes:
        starts.append(now)
        return b''

    limited = RateLimiter(2.0, clock=lambda: now, sleep=sleep).wrap(transport)
    for _ in range(3):
        limited('/API/x', {})

    assert starts == [0.0, 1.5, 3.0]
