# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for the RetroAchievements game database.'''

import re

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
lazy import math
lazy import shutil

lazy from contextlib import nullcontext, suppress

from frit.core.dat.plugin import DatabaseConfigError, DatabaseError, DatabasePlugin, DatabasePluginConfig, FetchOptions
from frit.core.dat.retroachievements.api import MAX_REQUEST_RATE
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.plugin import PopulateResult, ProgressUnit
lazy from frit.core.dat.retroachievements.api import RateLimiter, RetroAchievementsError
lazy from frit.core.dat.retroachievements.cache import RetroAchievementsCache
lazy from frit.core.dat.retroachievements.consoles import MATCHABLE_CONSOLE_IDS
lazy from frit.core.dat.retroachievements.lookup import client, console_database

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

    from frit.core.dat.plugin import FetchProgress, PopulateProgress
    from frit.core.dat.retroachievements.api import RetroAchievementsClient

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
        f'RetroAchievements web API key used to fetch the database and for refreshing cached data, or `null` for none. Obtain one from '
        f'{API_KEY_URL}.'
    ))
    max_outstanding_requests: int = field(default=4, doc=(
        'Maximum number of web API requests that may be outstanding at once while fetching the database. Must be at least 1.'
    ))
    requests_per_second: float = field(default=4.0, doc=(
        f'Maximum number of web API requests started per second while fetching the database. Must be greater than 0 and at most '
        f'{MAX_REQUEST_RATE}.'
    ))
    max_cache_ttl_seconds: int | None = field(default=None, doc=(
        'Maximum lifetime of cached responses in seconds, or null to use the response or endpoint default.'
    ))
    consoles: tuple[int, ...] | None = field(default=None, doc=(
        'IDs of the RetroAchievements consoles included when fetching or building a collection, or `null` for no filter.'
    ))

    def __post_init__(self: Self) -> None:
        DatabasePluginConfig.__post_init__(self)

        if self.api_key is not None and not isinstance(self.api_key, str):
            raise TypeError('api_key must be a string')

        if isinstance(self.max_outstanding_requests, bool) or not isinstance(self.max_outstanding_requests, int) \
                or self.max_outstanding_requests < 1:
            raise TypeError(f'max_outstanding_requests must be an integer of at least 1, not {self.max_outstanding_requests!r}')

        cap = self.max_cache_ttl_seconds
        if cap is not None and (type(cap) is not int or not 0 <= cap <= 2**63 - 1):
            raise TypeError('max_cache_ttl_seconds must be a non-negative integer or null')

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


class RetroAchievementsDatabasePlugin(
    DatabasePlugin[RetroAchievementsDatabaseConfig],
    name='RetroAchievements database',
    config=RetroAchievementsDatabaseConfig,
    config_requirements=frozendict({
        'api_key': _API_KEY_REQUIREMENT,
    }),
    db_id='retroachievements',
    description='The games supported by RetroAchievements, identified by their RetroAchievements hashes',
    dat_format='sqlite',
    homepage='https://retroachievements.org/',
    remote=True,
    exportable=False,
):
    '''The RetroAchievements game database, backed by a shared SQLite cache.'''
    __slots__ = ('_limiter',)

    def __init__(self: Self, config: RetroAchievementsDatabaseConfig) -> None:
        super().__init__(config)
        self._limiter = RateLimiter(config.requests_per_second, config.max_outstanding_requests)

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

    def cache(self: Self, *, api_key: str | None = None, connection_retries: int = 3) -> RetroAchievementsCache:
        '''Open the cache and defer creating a Web API client until a request is needed.'''
        return RetroAchievementsCache(
            self.fetch_path,
            lambda: self.client(api_key=api_key, shared_limit=False, connection_retries=connection_retries).with_limiter(self._limiter),
            base_url=self.source_url, max_cache_ttl_seconds=self.config.max_cache_ttl_seconds,
        )

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        cache = self.cache(connection_retries=options.connection_retries)
        with cache.access():
            selected = self._fetch_selection(cache, options)
            with nullcontext() if progress is None else progress('Fetching consoles', len(selected), ProgressUnit.ITEMS) as overall:
                names = cache.catalog_names() if progress is not None and selected else {}
                if progress is not None and any(console not in names for console in selected):
                    # A filtered update can run before the catalog is cached.
                    with suppress(RetroAchievementsError):
                        names.update((console.id, console.name) for console in cache.consoles())

                for console in selected:
                    if progress is None:
                        cache.ensure_inventory(console, force=True)
                    else:
                        with progress(names.get(console) or f'Console {console}', 1, ProgressUnit.ITEMS) as step:
                            cache.ensure_inventory(console, force=True)
                            step.advance()
                        if overall is not None:
                            overall.advance()
            if not isinstance(options, RetroAchievementsFetchOptions) or options.console_ranges is None:
                cache.publish(selected)

    def _fetch_selection(self: Self, cache: RetroAchievementsCache, options: FetchOptions) -> tuple[int, ...]:
        ranges = options.console_ranges if isinstance(options, RetroAchievementsFetchOptions) else None
        if ranges is not None:
            return tuple(sorted({console for group in ranges for console in group}))
        if self.config.consoles is not None:
            return self.config.consoles
        return tuple(console.id for console in cache.consoles(force=True))

    def finish_update(self: Self, progress: PopulateProgress | None, options: FetchOptions) -> PopulateResult:
        '''Compact inventories just validated by fetch, including one-off selections.'''
        cache = self.cache()
        with cache.access():
            if isinstance(options, RetroAchievementsFetchOptions) and options.console_ranges is not None:
                selected = self._fetch_selection(cache, options)
            else:
                selected = cache.selection() or ()
                cache.compact_catalog()
            for index, console in enumerate(selected, 1):
                cache.compact_inventory(console)
                if progress is not None:
                    progress(index, len(selected))
        return PopulateResult(updated=True, databases=len(selected))

    def clean(self: Self, *, parsed: bool = False) -> None:
        '''Remove the SQLite cache once in-flight readers and writers have finished.'''
        if self.state_path.is_symlink():
            raise DatabaseError(f'Cannot clean a symlinked database state directory: {self.state_path}')
        with self.cache().access(shared=False):
            try:
                shutil.rmtree(self.fetch_path)
            except FileNotFoundError:
                pass

    def _fetched_files(self: Self) -> bool:
        return self.cache().selection() is not None

    def _selected(self: Self, cache: RetroAchievementsCache, *, compact: bool = False) -> tuple[int, ...]:
        configured = self.config.consoles
        if configured is not None:
            return configured
        published = cache.selection()
        if published is not None:
            if compact:
                cache.compact_catalog()
            return published
        return tuple(console.id for console in cache.consoles(compact=compact))

    @property
    def populated(self: Self) -> bool:
        cache = self.cache()
        selected = self.config.consoles if self.config.consoles is not None else cache.selection()
        return selected is not None and all(cache.inventory_exists(console) for console in selected)

    @property
    def needs_update(self: Self) -> bool:
        cache = self.cache()
        selected = self.config.consoles if self.config.consoles is not None else cache.selection()
        return selected is not None and any(not cache.inventory_fresh(console) for console in selected)

    def populate(self: Self, progress: PopulateProgress | None = None, *, force: bool = False) -> PopulateResult:
        '''Refresh and compact the SQLite databases for the selected consoles.'''
        cache = self.cache()
        with cache.access():
            selected = self._selected(cache, compact=True)
            updated = cache.selection() is None or force
            for index, console in enumerate(selected, 1):
                updated |= cache.ensure_inventory(console, force=force, compact=True)
                if progress is not None:
                    progress(index, len(selected))
            if cache.selection() is None:
                cache.publish(selected, only_if_missing=True)
            return PopulateResult(updated=updated, databases=len(selected) if updated else 0)

    @property
    def collection(self: Self) -> DatabaseCollection | None:
        if not self.populated:
            return None
        cache = self.cache()
        return self._collection(cache, self._selected(cache))

    @staticmethod
    def _collection(cache: RetroAchievementsCache, selected: tuple[int, ...]) -> DatabaseCollection:
        names = cache.catalog_names()
        return DatabaseCollection(console_database(cache, console, names.get(console, '')) for console in selected)

    def _remote_collection(self: Self) -> DatabaseCollection:
        cache = self.cache()
        return self._collection(cache, tuple(console for console in self._selected(cache) if console in MATCHABLE_CONSOLE_IDS))


__all__: Final = (
    'API_KEY_URL',
    'RetroAchievementsDatabasePlugin',
    'RetroAchievementsDatabaseConfig',
    'RetroAchievementsFetchOptions',
)
