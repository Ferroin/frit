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

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import json
lazy import time

lazy from collections import deque
lazy from contextlib import ExitStack
lazy from datetime import UTC
lazy from email.utils import parsedate_to_datetime
lazy from math import isfinite
lazy from threading import BoundedSemaphore, Lock
lazy from urllib.parse import urlencode

lazy from niquests import ConnectionError, RequestException, Session, Timeout, __version__ as niquests_version
lazy from niquests.exceptions import ChunkedEncodingError, MultiplexingError

from frit.core.types.exceptions import FRITException
from frit.core.types.info import ObjectInfo
from frit.core.version import VERSION
lazy from frit.core.dat import REMOTE_AVAILABLE

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Iterator, Mapping
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from niquests import Response

    from frit.core.types.info import InfoDict

type Transport = Callable[[str, Mapping[str, str]], bytes]
'''A function performing an HTTP GET request of a path, with query string, on the API host with the given headers, returning the body.

   Transports raise RetroAchievementsError for failed requests. A transport
   that can pipeline requests also has a `pipeline` method, which returns a
   context manager providing a Pipeline that is only used while it is
   open, and only by the thread that opened it.'''

type Pipeline = Callable[[str, Mapping[str, str]], Callable[[], bytes]]
'''A function starting a request like a Transport, returning a function that waits for the response and returns its body.

   The responses of the requests started through a pipeline are waited for
   in the order the requests were started. Either function may raise
   RetroAchievementsError for failed requests.'''

_LOGGER: Final = logging.getLogger(__name__)

API_HOST: Final = 'retroachievements.org'
API_PATH: Final = '/API/'
USER_AGENT: Final = f'FRIT/{VERSION}'
DEFAULT_TIMEOUT: Final = 60.0
DEFAULT_CONCURRENCY: Final = 4
DEFAULT_REQUEST_RATE: Final = 4
MAX_REQUEST_RATE: Final = 64
_MAX_RETRIES: Final = 5
_HEADERS: Final = frozendict({'User-Agent': USER_AGENT, 'Accept': 'application/json'})


class RetroAchievementsError(FRITException):
    '''Raised when a request to the RetroAchievements web API fails or returns unexpected data.'''
    __slots__ = ()


class _ConnectionFailed(RetroAchievementsError):
    '''A failed connection or interrupted response.'''
    __slots__ = ()


class _RateLimited(RetroAchievementsError):
    '''An HTTP 429 response, with its Retry-After header if present.'''
    __slots__ = ('retry_after',)

    def __init__(self: Self, retry_after: str | None) -> None:
        super().__init__('RetroAchievements returned HTTP status 429 Too Many Requests')
        self.retry_after = retry_after

    def __reduce__(self: Self) -> tuple[type[Self], tuple[str | None], dict[str, object] | None]:
        return type(self), (self.retry_after,), self.__dict__ or None


def _retry_delay(retry_after: str | None, attempt: int) -> float:
    '''Interpret Retry-After as delay seconds or an HTTP date, with exponential backoff as a fallback.'''
    if retry_after is not None:
        value = retry_after.strip()
        if value.isascii() and value.isdecimal():
            seconds = float(value)
            if isfinite(seconds):
                return seconds
        else:
            try:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=UTC)
                return max(0.0, date.timestamp() - time.time())
            except (ValueError, OverflowError, OSError):
                pass

    return float(2**attempt)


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


@dataclass(kw_only=True, frozen=True, slots=True)
class HTTPReply:
    '''HTTP representation and metadata for cache validation.'''

    body: bytes
    status: int = 200
    cache_control: str | None = None
    last_modified: str | None = None
    age: str | None = None


class _HTTPTransport:
    '''A transport performing requests to `base_url` with niquests, as created by _https_transport().'''
    __slots__ = ('__base_url', '__timeout')

    def __init__(self: Self, timeout: float, base_url: str) -> None:
        self.__base_url = base_url
        self.__timeout = timeout

    def __open(self: Self, *, multiplexed: bool) -> Session:
        return Session(base_url=self.__base_url, timeout=self.__timeout, multiplexed=multiplexed, allow_incoming_cookies=False)

    @staticmethod
    @contextmanager
    def __errors(path: str) -> Iterator[None]:
        '''Raise RetroAchievementsError for failed requests, describing them without the query string, which holds the API key.'''
        try:
            yield
        except RequestException as exc:
            endpoint, _, query = path.partition('?')
            message = str(exc).replace(path, endpoint).replace(query, '<query hidden>') if query else str(exc)
            # niquests includes the URL in its errors, so the error is not chained, which would show it with the message.
            connection_failed = isinstance(exc, (ConnectionError, Timeout, ChunkedEncodingError, MultiplexingError))
            error = _ConnectionFailed if connection_failed else RetroAchievementsError
            raise error(f'Request to RetroAchievements failed: {message}') from None

    @classmethod
    def __start(cls: type[Self], session: Session, path: str, headers: Mapping[str, str]) -> Callable[[], HTTPReply]:
        '''Start a request, returning a function that waits for the response, as for Pipeline.'''
        with cls.__errors(path):
            response = session.get(path, headers={**headers, 'User-Agent': f'{USER_AGENT} niquests/{niquests_version}'}, allow_redirects=False)

        def result() -> HTTPReply:
            # Responses of multiplexed sessions are only received here.
            with cls.__errors(path):
                return cls.__body(response)

        return result

    @staticmethod
    def __body(response: Response) -> HTTPReply:
        '''Wait for a response and return its body.'''
        with response:
            if response.status_code == 429:
                raise _RateLimited(response.headers.get('Retry-After'))
            if response.status_code not in (200, 304):
                raise RetroAchievementsError(f'RetroAchievements returned HTTP status {response.status_code} {response.reason}')
            return HTTPReply(
                body=response.content or b'', status=response.status_code,
                cache_control=response.headers.get('Cache-Control'), last_modified=response.headers.get('Last-Modified'),
                age=response.headers.get('Age'),
            )

    def __call__(self: Self, path: str, headers: Mapping[str, str]) -> bytes:
        return self.response(path, headers).body

    def response(self: Self, path: str, headers: Mapping[str, str]) -> HTTPReply:
        '''Return the body, status and caching headers.'''
        with self.__open(multiplexed=False) as session:
            return self.__start(session, path, headers)()

    @contextmanager
    def pipeline(self: Self) -> Iterator[Pipeline]:
        '''Provide a Pipeline sending requests through its own session, which is closed when the context exits.

           The session multiplexes the requests over one connection when the
           server supports HTTP/2 or later, and otherwise waits for each
           response before the next request is sent.'''
        with self.__open(multiplexed=True) as session:
            def start(path: str, headers: Mapping[str, str]) -> Callable[[], bytes]:
                pending = self.__start(session, path, headers)
                return lambda: pending().body

            yield start


def _https_transport(timeout: float, *, base_url: str = f'https://{API_HOST}') -> Transport:
    '''Create a transport performing requests to `base_url` with niquests, which can pipeline requests.

       Each non-pipelined request uses its own session. Redirects are not
       followed, so that the API
       key cannot be sent to another host, and error messages never include
       the query string.'''
    return _HTTPTransport(timeout, base_url)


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
        rate: float = DEFAULT_REQUEST_RATE,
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

    def _defer(self: Self, delay: float) -> None:
        '''Delay new requests after a rate limit response.'''
        with self.__lock:
            self.__next = max(self.__next, self.__clock() + delay)

    @staticmethod
    @contextmanager
    def _slots(limiters: tuple[RateLimiter, ...], *, blocking: bool = True) -> Iterator[bool]:
        '''Reserve capacity and admit a request once every limiter allows it.

           If `blocking` is False and the capacity is not available, nothing
           is reserved and the context yields False instead of True.'''
        if not limiters:
            yield True
            return

        # The client keeps limiters in lock order, including when they are shared across clients.
        with ExitStack() as slots:
            for limiter in limiters:
                if not limiter.__semaphore.acquire(blocking=blocking):
                    slots.close()
                    yield False
                    return
                slots.callback(limiter.__semaphore.release)

            while True:
                with ExitStack() as locks:
                    for limiter in limiters:
                        locks.enter_context(limiter.__lock)
                    times = tuple(limiter.__clock() for limiter in limiters)
                    delays = tuple(limiter.__next - now for limiter, now in zip(limiters, times, strict=True))
                    latest = max(range(len(delays)), key=delays.__getitem__)
                    delay = delays[latest]
                    if delay <= 0:
                        for limiter, now in zip(limiters, times, strict=True):
                            limiter.__next = now + limiter.__interval
                        break

                limiters[latest].__sleep(delay)

            yield True

    def wrap(self: Self, transport: Transport, /) -> Transport:
        '''Return a transport making requests through `transport` within the limits.'''
        def limited(path: str, headers: Mapping[str, str]) -> bytes:
            with self._slots((self,)):
                return transport(path, headers)

        return limited


class RetroAchievementsClient:
    '''A client for the RetroAchievements web API, as described for the module.

       `api_key` is the web API key to authenticate with. Requests are made
       with `transport`, which defaults to making HTTPS requests to the API
       with the given `timeout` in seconds. `connection_retries` sets
       how many times to retry a failed connection or interrupted read.
       The default transport requires the niquests package from the `remote`
       extra; RetroAchievementsError is raised if it is not installed.'''
    __slots__ = (
        '__api_key',
        '__connection_retries',
        '__limiters',
        '__transport',
    )

    def __init__(
        self: Self, api_key: str, /, *, transport: Transport | None = None, timeout: float = DEFAULT_TIMEOUT, connection_retries: int = 0,
    ) -> None:
        if not api_key:
            raise ValueError('A RetroAchievements web API key is required')

        self.__api_key = api_key
        self.__connection_retries = connection_retries
        self.__limiters: tuple[RateLimiter, ...] = ()
        if transport is None and not REMOTE_AVAILABLE:
            raise RetroAchievementsError('The RetroAchievements web API requires the niquests package from the `remote` extra.')

        self.__transport = _https_transport(timeout) if transport is None else transport

    def __repr__(self: Self) -> str:
        return f'{type(self).__name__}(<api key hidden>)'

    def limited(self: Self, rate: float = DEFAULT_REQUEST_RATE, concurrency: int = DEFAULT_CONCURRENCY, /) -> RetroAchievementsClient:
        '''Return a client making requests through this client's transport, limited as described for RateLimiter.

           Any limits of this client still apply to the returned client.'''
        return self.with_limiter(RateLimiter(rate, concurrency))

    def with_limiter(self: Self, limiter: RateLimiter, /) -> RetroAchievementsClient:
        '''Return a client making requests through this client's transport, limited by `limiter`.

           Any limits of this client still apply to the returned client.'''
        client = type(self)(self.__api_key, transport=self.__transport)
        client.__connection_retries = self.__connection_retries
        if limiter not in self.__limiters:
            client.__limiters = tuple(sorted((limiter, *self.__limiters), key=id))
        else:
            client.__limiters = self.__limiters
        return client

    def __retry_delay(self: Self, exc: _RateLimited, attempt: int) -> float:
        '''Log the rate limit and defer the limiters, returning the delay or raising `exc` if no retries are left.'''
        _LOGGER.info(str(exc))
        delay = _retry_delay(exc.retry_after, attempt)
        for limiter in self.__limiters:
            limiter._defer(delay)
        if attempt == _MAX_RETRIES:
            raise exc
        return delay

    def __wait(self: Self, delay: float) -> None:
        '''Wait before a retry when no limiter delays it.'''
        if not self.__limiters and delay:
            time.sleep(delay)

    def __fetch(
        self: Self, path: str, headers: Mapping[str, str], *, rate_retries: int = 0, connection_retries: int = 0,
    ) -> HTTPReply:
        '''Retry rate limits and connection failures through the same limiters.'''
        while True:
            with RateLimiter._slots(self.__limiters):
                try:
                    if isinstance(self.__transport, _HTTPTransport):
                        return self.__transport.response(path, headers)
                    return HTTPReply(body=self.__transport(path, headers))
                except _RateLimited as exc:
                    delay = self.__retry_delay(exc, rate_retries)
                except _ConnectionFailed:
                    if connection_retries >= self.__connection_retries:
                        raise
                    connection_retries += 1
                    continue

            self.__wait(delay)
            rate_retries += 1

    def __fetch_pipelined(self: Self, paths: Iterable[str], headers: Mapping[str, str], window: int) -> Generator[bytes]:
        '''Yield the response bodies of `paths` in order, pipelining up to `window` requests where possible.

           Each pipelined request holds the capacity of the limiters until its
           response is read, and a request waits for the oldest response
           instead of blocking when capacity is not available, so that
           pipelines sharing limiters cannot wait for each other. Failed
           requests are retried as by __fetch() once they are the oldest.'''
        pipeline: Callable[[], AbstractContextManager[Pipeline]] | None = getattr(self.__transport, 'pipeline', None)
        if pipeline is None or window < 2:
            yield from (self.__fetch(path, headers).body for path in paths)
            return

        def finish(path: str, result: Callable[[], bytes] | _ConnectionFailed, slots: ExitStack) -> bytes:
            rate_retries = connection_retries = 0
            delay = 0.0
            with slots:
                try:
                    if isinstance(result, _ConnectionFailed):
                        raise result
                    return result()
                except _RateLimited as exc:
                    delay = self.__retry_delay(exc, 0)
                    rate_retries = 1
                except _ConnectionFailed:
                    if self.__connection_retries <= 0:
                        raise
                    connection_retries = 1

            self.__wait(delay)
            return self.__fetch(path, headers, rate_retries=rate_retries, connection_retries=connection_retries).body

        pending: deque[tuple[str, Callable[[], bytes] | _ConnectionFailed, ExitStack]] = deque()
        with pipeline() as start:
            try:
                for path in paths:
                    while True:
                        if len(pending) < window:
                            slots = ExitStack()
                            if slots.enter_context(RateLimiter._slots(self.__limiters, blocking=not pending)):
                                break
                            slots.close()
                        yield finish(*pending.popleft())

                    with slots:
                        result: Callable[[], bytes] | _ConnectionFailed
                        try:
                            result = start(path, headers)
                        except _ConnectionFailed as exc:
                            if self.__connection_retries <= 0:
                                raise
                            result = exc
                        pending.append((path, result, slots.pop_all()))

                while pending:
                    yield finish(*pending.popleft())
            finally:
                for _, _, slots in pending:
                    slots.close()

    def __path(self: Self, endpoint: str, params: Mapping[str, int | str]) -> str:
        _LOGGER.debug(f'Requesting {endpoint} from RetroAchievements with {params}')
        return f'{API_PATH}{endpoint}?{urlencode({**params, 'y': self.__api_key})}'

    @staticmethod
    def __decode(endpoint: str, body: bytes) -> object:
        try:
            return json.loads(body)
        except ValueError as exc:
            raise RetroAchievementsError(f'Invalid JSON returned by {endpoint}') from exc

    def request(self: Self, endpoint: str, /, **params: int | str) -> object:
        '''Request an endpoint, such as `API_GetGameList.php`, with the given query parameters, returning the decoded JSON response.'''
        return self.__decode(endpoint, self.__fetch(self.__path(endpoint, params), _HEADERS).body)

    def request_cached(
        self: Self, endpoint: str, /, *, last_modified: str | None = None, **params: int | str,
    ) -> tuple[HTTPReply, object]:
        '''Build a conditional request and decode a successful response.'''
        headers = dict(_HEADERS)
        if last_modified is not None:
            headers['If-Modified-Since'] = last_modified
        reply = self.__fetch(self.__path(endpoint, params), headers)
        return reply, self.__decode(endpoint, reply.body) if reply.status == 200 else None

    def request_many(self: Self, endpoint: str, params: Iterable[Mapping[str, int | str]], /, *, window: int) -> Generator[object]:
        '''Request an endpoint once for each set of query parameters, yielding the decoded JSON responses in order.

           Up to `window` requests are pipelined when the transport supports
           it, while the limits of the client still apply; otherwise the
           requests are made one at a time. Requests are only started as the
           responses are consumed, and closing the iterator abandons any that
           are still outstanding.'''
        bodies = self.__fetch_pipelined((self.__path(endpoint, item) for item in params), _HEADERS, window)
        try:
            yield from (self.__decode(endpoint, body) for body in bodies)
        finally:
            bodies.close()

    def consoles(self: Self, *, active_only: bool = False, game_systems_only: bool = True) -> tuple[Console, ...]:
        '''List the RetroAchievements consoles, optionally only active ones, and by default only game systems.'''
        response = self.request('API_GetConsoleIDs.php', a=int(active_only), g=int(game_systems_only))

        return decode_consoles(response)

    def games(self: Self, console_id: int, /, *, achievements_only: bool = False) -> tuple[Game, ...]:
        '''List the games for a console with their supported hashes, optionally only the games that have achievements.'''
        response = self.request('API_GetGameList.php', i=console_id, h=1, f=int(achievements_only))

        return decode_games(response, console_id)

    def game_hashes(self: Self, game_id: int, /) -> tuple[GameHash, ...]:
        '''List the hashes linked to a game, with their details.'''
        return _game_hashes(self.request('API_GetGameHashes.php', i=game_id))

    def game_hashes_many(self: Self, game_ids: Iterable[int], /, *, window: int = DEFAULT_CONCURRENCY) -> Generator[tuple[GameHash, ...]]:
        '''List the hashes linked to each game, as for game_hashes(), pipelining the requests as for request_many().'''
        responses = self.request_many('API_GetGameHashes.php', ({'i': game_id} for game_id in game_ids), window=window)
        try:
            yield from map(_game_hashes, responses)
        finally:
            responses.close()


def decode_consoles(response: object) -> tuple[Console, ...]:
    '''Decode the corresponding Web API representation.'''
    return tuple(
        Console(
            id=_field(item, 'ID', int),
            name=_field(item, 'Name', str),
            active=_field(item, 'Active', bool, True),
            game_system=_field(item, 'IsGameSystem', bool, True),
        )
        for item in _objects(response, 'consoles')
    )


def decode_games(response: object, console_id: int) -> tuple[Game, ...]:
    '''Decode the corresponding Web API representation.'''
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


def _game_hashes(response: object) -> tuple[GameHash, ...]:
    '''Decode a response of `API_GetGameHashes.php`.'''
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
    'DEFAULT_REQUEST_RATE',
    'DEFAULT_TIMEOUT',
    'MAX_REQUEST_RATE',
    'USER_AGENT',
    'Console',
    'Game',
    'GameHash',
    'Pipeline',
    'RateLimiter',
    'RetroAchievementsClient',
    'RetroAchievementsError',
    'Transport',
    'HTTPReply',
    'decode_consoles',
    'decode_games',
)
