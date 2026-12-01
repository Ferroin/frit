# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for the RetroAchievements game database.'''

import re

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
lazy import json
lazy import math

lazy from contextlib import ExitStack
lazy from threading import Lock

from frit.core.dat.plugin import DatabaseConfigError, DatabasePlugin, DatabasePluginConfig, FetchOptions
from frit.core.dat.retroachievements.api import MAX_REQUEST_RATE
lazy from frit.core.dat.plugin import ProgressUnit, _write_atomic
lazy from frit.core.dat.retroachievements.api import RetroAchievementsClient
lazy from frit.core.dat.retroachievements.lookup import client
lazy from frit.core.dat.retroachievements.snapshot import ACTIVE_CONSOLES, INDEX, active_consoles, prepare_dump

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path
    from typing import Final, Self

    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.plugin import FetchProgress, ProgressStep
    from frit.core.dat.retroachievements.api import Console, RetroAchievementsClient

API_KEY_URL: Final = 'https://retroachievements.org/settings?tab=applications'
'''Where users can obtain a RetroAchievements web API key.'''

_MAX_CONSOLE_RANGE: Final = 0x1_0000
_CONSOLE_RANGE: Final = re.compile(r'([0-9]{1,9})(?:\s*-\s*([0-9]{1,9}))?')

_API_KEY_REQUIREMENT: Final = 'Fetching the RetroAchievements database and looking up ROMs with the RetroAchievements web API.'


@dataclass(kw_only=True, frozen=True, slots=True)
class RetroAchievementsDatabaseConfig(DatabasePluginConfig):
    '''Configuration of the RetroAchievements database plugin.

       `source_url` replaces the base URL of the web API, `https://retroachievements.org`.'''
    api_key: str | None = field(default=None, repr=False, doc=(
        f'RetroAchievements web API key used to fetch the database and for remote lookups, or `null` for none. Obtain one from '
        f'{API_KEY_URL}.'
    ))
    max_outstanding_requests: int = field(default=4, doc=(
        'Maximum number of web API requests that may be outstanding at once while fetching the database. Must be at least 1.'
    ))
    requests_per_second: float = field(default=4.0, doc=(
        f'Maximum number of web API requests started per second while fetching the database. Must be greater than 0 and at most '
        f'{MAX_REQUEST_RATE}.'
    ))
    consoles: tuple[int, ...] | None = field(default=None, doc=(
        'IDs of the RetroAchievements consoles included when fetching or building the live collection, or `null` for no filter.'
    ))

    def __post_init__(self: Self) -> None:
        DatabasePluginConfig.__post_init__(self)

        if self.api_key is not None and not isinstance(self.api_key, str):
            raise TypeError('api_key must be a string')

        if isinstance(self.max_outstanding_requests, bool) or not isinstance(self.max_outstanding_requests, int) \
                or self.max_outstanding_requests < 1:
            raise TypeError(f'max_outstanding_requests must be an integer of at least 1, not {self.max_outstanding_requests!r}')

        rate = self.requests_per_second

        if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate) or not 0 < rate <= MAX_REQUEST_RATE:
            raise TypeError(f'requests_per_second must be a number greater than 0 and at most {MAX_REQUEST_RATE}, not {rate!r}')

        object.__setattr__(self, 'requests_per_second', float(rate))
        consoles: object = self.consoles

        if consoles is not None:
            # Configuration files supply lists, which are normalized to a sorted tuple without duplicates.
            if not isinstance(consoles, (list, tuple)) or not consoles \
                    or not all(isinstance(console, int) and not isinstance(console, bool) and console >= 0 for console in consoles):
                raise TypeError(f'consoles must be a non-empty sequence of console IDs, not {consoles!r}')

            object.__setattr__(self, 'consoles', tuple(sorted(set(consoles))))


@dataclass(kw_only=True, frozen=True, slots=True)
class RetroAchievementsFetchOptions(FetchOptions):
    '''Options for fetching the RetroAchievements database.'''
    console_ranges: tuple[range, ...] | None = None
    '''If given, only consoles whose IDs are in one of these ranges are fetched.'''


def _has_snapshot(path: Path) -> bool:
    if not path.is_dir():
        return False

    active = active_consoles(path)
    directories = (path / str(console) for console in active) if active is not None else path.iterdir()
    return any(child.name.isdecimal() and (child / INDEX).is_file() for child in directories)


class _DumpObserver:
    '''Reports the progress of a dump as one step for the consoles and one step for the games of each console being dumped.'''
    __slots__ = ('__active', '__consoles', '__lock', '__progress', '__stack')

    def __init__(self: Self, progress: FetchProgress, stack: ExitStack) -> None:
        self.__progress = progress
        self.__stack = stack
        self.__consoles: ProgressStep | None = None
        self.__active: dict[int, tuple[ExitStack, ProgressStep]] = {}
        self.__lock = Lock()

    def consoles(self: Self, handled: int, total: int, finished: Console | None = None) -> None:
        with self.__lock:
            if self.__consoles is None:
                self.__consoles = self.__stack.enter_context(self.__progress('Consoles', total, ProgressUnit.ITEMS))

            if finished is not None and finished.id in self.__active:
                self.__active.pop(finished.id)[0].close()

            self.__consoles.update(handled, total)

    def games(self: Self, console: Console, handled: int, total: int | None) -> None:
        with self.__lock:
            active = self.__active.get(console.id)

            if active is None:
                stack = ExitStack()
                label = ''.join(character if character.isprintable() else ' ' for character in console.name)
                active = (stack, stack.enter_context(self.__progress(label, total, ProgressUnit.ITEMS)))
                self.__active[console.id] = active
                self.__stack.push(stack.__exit__)

            active[1].update(handled, total)


class RetroAchievementsDatabasePlugin(
    DatabasePlugin[RetroAchievementsDatabaseConfig],
    name='RetroAchievements database',
    config=RetroAchievementsDatabaseConfig,
    config_requirements=frozendict({
        'api_key': _API_KEY_REQUIREMENT,
    }),
    db_id='retroachievements',
    description='The games supported by RetroAchievements, identified by their RetroAchievements hashes',
    dat_format='frit-ra-json',
    homepage='https://retroachievements.org/',
    remote=True,
    exportable=False,
):
    '''The RetroAchievements game database.

       Fetching dumps every game system from the web API as snapshots, as
       described for frit.core.dat.retroachievements.snapshot.prepare_dump(),
       including the details of every hash. An interrupted fetch resumes
       where it stopped. Before it is fetched, the first of
       `discover_paths` that holds console snapshots is used; there are
       none by default. Only the consoles in the `console_ranges` of
       RetroAchievementsFetchOptions, if given, or else in the configured
       `consoles`, if any, are fetched. Match values select the consoles
       as described for `_match_options()`. A regular fetch publishes the
       active console IDs for local use. A one-off selection can refresh
       snapshots without changing which consoles are active. The old
       snapshot directories are retained for readers using them.
       `remote_collection` caches its console
       catalog per plugin instance, applies the configured console filter, and
       reads games from the web API as they are needed. Both require `api_key`.
       The snapshots are built from web API data, so the database cannot be exported.'''
    __slots__ = ('__remote_collection_cache', '__remote_collection_lock')

    def __init__(self: Self, config: RetroAchievementsDatabaseConfig) -> None:
        super().__init__(config)
        self.__remote_collection_cache: DatabaseCollection | None = None
        self.__remote_collection_lock = Lock()

    @classmethod
    def _match_options(cls: type[Self], values: tuple[str, ...], /) -> frozendict[str, object]:
        '''Use the values as the `consoles` to fetch.

           Each value is a comma-separated list of console IDs, or of
           inclusive ranges of them written as `X-Y`, such as `4,10-12`.'''
        consoles: set[int] = set()

        for item in (item.strip() for value in values for item in value.split(',')):
            match = _CONSOLE_RANGE.fullmatch(item)

            if match is None:
                raise DatabaseConfigError(f'Expected a console ID or an inclusive X-Y range of them, not {item!r}')

            start = int(match[1])
            end = start if match[2] is None else int(match[2])

            if end < start:
                raise DatabaseConfigError(f'The end of a console range must be at least its start, not {item!r}')

            if end - start >= _MAX_CONSOLE_RANGE:
                raise DatabaseConfigError(f'A console range may hold at most {_MAX_CONSOLE_RANGE} IDs, not {item!r}')

            consoles.update(range(start, end + 1))

        return frozendict({'consoles': tuple(sorted(consoles))})

    def client(self: Self, *, api_key: str | None = None, shared_limit: bool = True, connection_retries: int = 0) -> RetroAchievementsClient:
        '''Return a web API client using `api_key`, or the configured key if it is None, and the configured URL.

           Requests share the rate limit used for lookups unless `shared_limit` is False.
           Raises DatabaseConfigError if there is no API key.'''
        try:
            return client(
                api_key or self.config.api_key, shared_limit=shared_limit, connection_retries=connection_retries, base_url=self.source_url,
            )
        except ValueError as exc:
            raise DatabaseConfigError(str(exc)) from exc

    @property
    def snapshot_path(self: Self) -> Path:
        '''The directory holding the console snapshots, which is the first source if there is one, and otherwise `fetch_path`.'''
        sources = self.sources()
        return sources[0] if sources else self.fetch_path

    @contextmanager
    def snapshot_sources(self: Self) -> Iterator[Path]:
        '''Yield the snapshot directory while holding the lock on fetched files.'''
        with self._hold_fetch_files():
            yield self.snapshot_path

    def _discover(self: Self) -> tuple[Path, ...]:
        '''Return the first of `discover_paths` holding a console snapshot, which is none by default.'''
        return next(((path,) for path in self.discover_paths if _has_snapshot(path)), ())

    def _fetched_files(self: Self) -> bool:
        # An empty published selection is still managed state and takes precedence over discovery.
        return (self.fetch_path / ACTIVE_CONSOLES).is_file() or super()._fetched_files()

    def _source_key(self: Self, sources: Sequence[Path], /) -> str | None:
        # The generic source scan skips dotfiles, including the active console list.
        return json.dumps(tuple(active_consoles(root) for root in sources))

    def _parse_paths(self: Self, sources: Sequence[Path], /) -> tuple[Path, ...]:
        paths: list[Path] = []
        for root in sources:
            active = active_consoles(root)
            if active is None:
                paths.append(root)
            else:
                paths.extend(index for console in active if (index := root / str(console) / INDEX).is_file())
        return tuple(paths)

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        remote = self.client(shared_limit=False, connection_retries=options.connection_retries)

        console_ranges = options.console_ranges if isinstance(options, RetroAchievementsFetchOptions) else None

        configured = self.config.consoles
        consoles = sorted({console for ids in console_ranges for console in ids}) if console_ranges is not None else (
            None if configured is None else list(configured)
        )

        with ExitStack() as stack:
            observer = None if progress is None else _DumpObserver(progress, stack)
            snapshots = prepare_dump(
                remote, target, consoles=consoles, hash_details=True, rate=self.config.requests_per_second,
                concurrency=self.config.max_outstanding_requests, observer=observer,
            )

        if console_ranges is None:
            active = sorted(int(path.name) for path in snapshots)
            _write_atomic(target / ACTIVE_CONSOLES, json.dumps(active).encode('utf-8'))

    def _remote_collection(self: Self) -> DatabaseCollection:
        from frit.core.dat.retroachievements.consoles import MATCHABLE_CONSOLE_IDS
        from frit.core.dat.retroachievements.database import RetroAchievementsLive

        with self.__remote_collection_lock:
            if self.__remote_collection_cache is None:
                remote = self.client()
                allowed = self.config.consoles
                consoles = (
                    console for console in remote.consoles()
                    if console.id in MATCHABLE_CONSOLE_IDS and (allowed is None or console.id in allowed)
                )
                self.__remote_collection_cache = RetroAchievementsLive.collection(remote, consoles=consoles)

            return self.__remote_collection_cache


__all__: Final = (
    'API_KEY_URL',
    'RetroAchievementsDatabasePlugin',
    'RetroAchievementsDatabaseConfig',
    'RetroAchievementsFetchOptions',
)
