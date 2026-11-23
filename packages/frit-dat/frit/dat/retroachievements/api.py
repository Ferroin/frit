# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''A client for the RetroAchievements web API, and the data it returns.

   The endpoints used, as documented at https://api-docs.retroachievements.org/,
   are:

   - `API_GetConsoleIDs.php`, listing the consoles as objects with `ID`,
     `Name`, `Active`, and `IsGameSystem` fields.
   - `API_GetGameList.php`, listing the games for a console as objects with
     `ID`, `Title`, `ConsoleID`, `NumAchievements`, `NumLeaderboards`,
     `Points`, and `DateModified` fields, and, if requested with `h=1`, a
     `Hashes` field listing the MD5 RetroAchievements hashes supported for
     the game.
   - `API_GetGameHashes.php`, listing the hashes linked to a game in a
     `Results` field, as objects with `MD5`, `Name`, `Labels`, and `PatchUrl`
     fields, where `PatchUrl` is set if the hash requires a patch to be
     applied to the ROM before it can be used.

   Every request is authenticated with a web API key in the `y` parameter.
   The key is never included in error messages or the representation of
   the client.'''

import logging

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import json
lazy import time

lazy from http.client import HTTPException, HTTPSConnection
lazy from threading import BoundedSemaphore, Lock
lazy from urllib.parse import urlencode

from frit.core.types.exceptions import FRITException
from frit.core.types.info import ObjectInfo
from frit.core.version import VERSION

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Final, Self

    from frit.core.types.info import InfoDict

type Transport = Callable[[str, Mapping[str, str]], bytes]
'''A function performing an HTTP GET request of a path, with query string, on the API host with the given headers, returning the body.

   Transports raise RetroAchievementsError for failed requests.'''

_LOGGER: Final = logging.getLogger(__name__)

API_HOST: Final = 'retroachievements.org'
API_PATH: Final = '/API/'
USER_AGENT: Final = f'frit/{VERSION}'
DEFAULT_TIMEOUT: Final = 60.0
DEFAULT_CONCURRENCY: Final = 4
MAX_REQUEST_RATE: Final = 64


class RetroAchievementsError(FRITException):
    '''Raised when a request to the RetroAchievements web API fails or returns unexpected data.'''
    __slots__ = ()


@dataclass(kw_only=True, frozen=True, slots=True)
class Console(ObjectInfo):
    '''A RetroAchievements console.'''
    id: int
    name: str
    active: bool = True
    game_system: bool = True

    @property
    def info(self: Self) -> InfoDict:
        return {'id': self.id, 'name': self.name, 'active': self.active, 'game_system': self.game_system}


@dataclass(kw_only=True, frozen=True, slots=True)
class GameHash(ObjectInfo):
    '''A RetroAchievements hash linked to a game.

       `md5` is the hash, as lowercase hexadecimal. `name` and `labels` are
       the name of the file the hash was linked for and the labels given
       to it, such as `nointro`, and `patch_url` is the URL of the patch
       that must be applied to the ROM for it to be supported, if any. The
       details other than `md5` are only known if they were requested.'''
    md5: str
    name: str | None = None
    labels: tuple[str, ...] = ()
    patch_url: str | None = None

    @property
    def info(self: Self) -> InfoDict:
        return {'md5': self.md5, 'name': self.name, 'labels': self.labels, 'patch_url': self.patch_url}


@dataclass(kw_only=True, frozen=True, slots=True)
class Game(ObjectInfo):
    '''A RetroAchievements game, with the hashes linked to it.'''
    id: int
    title: str
    console_id: int
    achievements: int = 0
    leaderboards: int = 0
    points: int = 0
    modified: str | None = None
    hashes: tuple[GameHash, ...] = ()

    @property
    def info(self: Self) -> InfoDict:
        return {
            'id': self.id,
            'title': self.title,
            'console_id': self.console_id,
            'achievements': self.achievements,
            'leaderboards': self.leaderboards,
            'points': self.points,
            'modified': self.modified,
            'hashes': tuple(h.info for h in self.hashes),
        }


def _field[T](data: Mapping[str, object], key: str, kind: type[T], default: T | None = None) -> T:
    '''Get a field of an API object, checking its type.'''
    value = data.get(key, default)

    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise RetroAchievementsError(f'Unexpected value for {key} in API response: {value!r}')

    return value


def _objects(value: object, what: str) -> list[Mapping[str, object]]:
    '''Check that an API response is a list of objects.'''
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise RetroAchievementsError(f'Unexpected API response for {what}')

    return value


def _https_transport(timeout: float) -> Transport:
    '''Create a transport performing requests over HTTPS with http.client.'''
    def transport(path: str, headers: Mapping[str, str]) -> bytes:
        connection = HTTPSConnection(API_HOST, timeout=timeout)

        try:
            connection.request('GET', path, headers=dict(headers))
            response = connection.getresponse()
            body = response.read()
        except (HTTPException, OSError) as exc:
            raise RetroAchievementsError(f'Request to RetroAchievements failed: {exc}') from exc
        finally:
            connection.close()

        if response.status != 200:
            raise RetroAchievementsError(f'RetroAchievements returned HTTP status {response.status} {response.reason}')

        return body

    return transport


class RateLimiter:
    '''Limits the rate and concurrency of requests made through a transport.

       Requests are started at most `rate` times per second, with at most
       `concurrency` requests outstanding at any time. Requests that would
       exceed either limit wait until they no longer would. `clock` and
       `sleep` default to time.monotonic() and time.sleep().'''
    __slots__ = (
        '__clock',
        '__interval',
        '__lock',
        '__next',
        '__semaphore',
        '__sleep',
    )

    def __init__(
        self: Self,
        rate: float = MAX_REQUEST_RATE,
        concurrency: int = DEFAULT_CONCURRENCY,
        /, *,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        if not 0 < rate <= MAX_REQUEST_RATE:
            raise ValueError(f'The request rate must be greater than zero and at most {MAX_REQUEST_RATE} per second')
        if isinstance(concurrency, bool) or not isinstance(concurrency, int) or concurrency < 1:
            raise ValueError('The outstanding request limit must be a positive integer')

        self.__interval = 1 / rate
        self.__semaphore = BoundedSemaphore(concurrency)
        self.__lock = Lock()
        self.__next = float('-inf')
        self.__clock = time.monotonic if clock is None else clock
        self.__sleep = time.sleep if sleep is None else sleep

    def __wait(self: Self) -> None:
        '''Space request starts even when a waiting thread wakes later than scheduled.'''
        with self.__lock:
            now = self.__clock()

            while now < self.__next:
                self.__sleep(self.__next - now)
                now = self.__clock()

            self.__next = now + self.__interval

    def wrap(self: Self, transport: Transport, /) -> Transport:
        '''Return a transport making requests through `transport` within the limits.'''
        def limited(path: str, headers: Mapping[str, str]) -> bytes:
            with self.__semaphore:
                self.__wait()
                return transport(path, headers)

        return limited


class RetroAchievementsClient:
    '''A client for the RetroAchievements web API, as described for the module.

       `api_key` is the web API key to authenticate with. Requests are made
       with `transport`, which defaults to making HTTPS requests to the API
       with the given `timeout` in seconds.'''
    __slots__ = (
        '__api_key',
        '__transport',
    )

    def __init__(self: Self, api_key: str, /, *, transport: Transport | None = None, timeout: float = DEFAULT_TIMEOUT) -> None:
        if not api_key:
            raise ValueError('A RetroAchievements web API key is required')

        self.__api_key = api_key
        self.__transport = _https_transport(timeout) if transport is None else transport

    def __repr__(self: Self) -> str:
        return f'{type(self).__name__}(<api key hidden>)'

    def limited(self: Self, rate: float = MAX_REQUEST_RATE, concurrency: int = DEFAULT_CONCURRENCY, /) -> RetroAchievementsClient:
        '''Return a client making requests through this client's transport, limited as described for RateLimiter.

           Any limits of this client still apply to the returned client.'''
        return self.with_limiter(RateLimiter(rate, concurrency))

    def with_limiter(self: Self, limiter: RateLimiter, /) -> RetroAchievementsClient:
        '''Return a client making requests through this client's transport, limited by `limiter`.

           Any limits of this client still apply to the returned client.'''
        return type(self)(self.__api_key, transport=limiter.wrap(self.__transport))

    def request(self: Self, endpoint: str, /, **params: int | str) -> object:
        '''Request an endpoint, such as `API_GetGameList.php`, with the given query parameters, returning the decoded JSON response.'''
        query = urlencode({**params, 'y': self.__api_key})
        _LOGGER.debug(f'Requesting {endpoint} from RetroAchievements with {params}')
        body = self.__transport(f'{API_PATH}{endpoint}?{query}', {'User-Agent': USER_AGENT, 'Accept': 'application/json'})

        try:
            return json.loads(body)
        except ValueError as exc:
            raise RetroAchievementsError(f'Invalid JSON returned by {endpoint}') from exc

    def consoles(self: Self, *, active_only: bool = False, game_systems_only: bool = True) -> tuple[Console, ...]:
        '''List the RetroAchievements consoles, optionally only active ones, and by default only game systems.'''
        response = self.request('API_GetConsoleIDs.php', a=int(active_only), g=int(game_systems_only))

        return tuple(
            Console(
                id=_field(item, 'ID', int),
                name=_field(item, 'Name', str),
                active=_field(item, 'Active', bool, True),
                game_system=_field(item, 'IsGameSystem', bool, True),
            )
            for item in _objects(response, 'consoles')
        )

    def games(self: Self, console_id: int, /, *, achievements_only: bool = False) -> tuple[Game, ...]:
        '''List the games for a console with their supported hashes, optionally only the games that have achievements.'''
        response = self.request('API_GetGameList.php', i=console_id, h=1, f=int(achievements_only))

        return tuple(
            Game(
                id=_field(item, 'ID', int),
                title=_field(item, 'Title', str),
                console_id=_field(item, 'ConsoleID', int, console_id),
                achievements=_field(item, 'NumAchievements', int, 0),
                leaderboards=_field(item, 'NumLeaderboards', int, 0),
                points=_field(item, 'Points', int, 0),
                modified=_optional(item, 'DateModified'),
                hashes=tuple(GameHash(md5=md5.lower()) for md5 in _strings(item.get('Hashes', []), 'Hashes')),
            )
            for item in _objects(response, 'games')
        )

    def game_hashes(self: Self, game_id: int, /) -> tuple[GameHash, ...]:
        '''List the hashes linked to a game, with their details.'''
        response = self.request('API_GetGameHashes.php', i=game_id)
        results = response.get('Results') if isinstance(response, dict) else None

        return tuple(
            GameHash(
                md5=_field(item, 'MD5', str).lower(),
                name=_optional(item, 'Name'),
                labels=_strings(item.get('Labels') or [], 'Labels'),
                patch_url=_optional(item, 'PatchUrl'),
            )
            for item in _objects(results, 'game hashes')
        )


def _optional(data: Mapping[str, object], key: str) -> str | None:
    '''Get an optional string field of an API object, treating empty strings as missing.'''
    value = data.get(key)
    return value if isinstance(value, str) and value else None


def _strings(value: object, key: str) -> tuple[str, ...]:
    '''Check that a field of an API object is a list of strings.'''
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise RetroAchievementsError(f'Unexpected value for {key} in API response: {value!r}')

    return tuple(value)


__all__: Final = (
    'API_HOST',
    'API_PATH',
    'DEFAULT_CONCURRENCY',
    'DEFAULT_TIMEOUT',
    'MAX_REQUEST_RATE',
    'USER_AGENT',
    'Console',
    'Game',
    'GameHash',
    'RateLimiter',
    'RetroAchievementsClient',
    'RetroAchievementsError',
    'Transport',
)
