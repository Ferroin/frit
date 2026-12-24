# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared RetroAchievements cache-backed lookup for frontends.'''

from typing import TYPE_CHECKING

lazy from frit.core.dat.match import MatchSubject
lazy from frit.core.rom.cache import HashValue
lazy from frit.core.rom.helpers.playlist import retroachievements_target

from .api import DEFAULT_REQUEST_RATE, RateLimiter
lazy from .api import DEFAULT_TIMEOUT, Console, RetroAchievementsClient, _https_transport
lazy from .cache import RetroAchievementsCache
lazy from .consoles import console_ids
lazy from .database import HASH, RetroAchievementsCached

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.dat.match import DatabaseMatch
    from frit.core.rom.base import ROM

_RATE_LIMITER: Final = RateLimiter(DEFAULT_REQUEST_RATE, 1)
_CONSOLE_NAMES: Final = frozendict({27: 'Arcade', 59: 'ZX Spectrum'})


def client(
    api_key: str | None, *, shared_limit: bool = True, connection_retries: int = 0, base_url: str | None = None,
) -> RetroAchievementsClient:
    '''Create a client, or explain how to obtain the required key.

       Use the shared lookup limiter by default. Dump callers provide their
       own limiter for the duration of the dump. `base_url` replaces the
       base URL of the web API, `https://retroachievements.org`.'''
    if not api_key:
        raise ValueError(
            'A RetroAchievements API key is required. Obtain one from '
            'https://retroachievements.org/settings?tab=applications '
            'and set the api_key option of the retroachievements plugin of frit.core.dat.databases, or pass it directly.'
        )
    transport = None if base_url is None else _https_transport(DEFAULT_TIMEOUT, base_url=base_url.rstrip('/'))
    remote = RetroAchievementsClient(api_key, transport=transport, connection_retries=connection_retries)
    return remote.with_limiter(_RATE_LIMITER) if shared_limit else remote


def console_database(cache: RetroAchievementsCache, console: int, platform: str = '', /) -> RetroAchievementsCached:
    '''Open a console inventory through the shared cache.'''
    return RetroAchievementsCached(cache, Console(id=console, name=platform or _CONSOLE_NAMES.get(console, str(console))))


def lookup(
    rom: ROM, /, *, cache: RetroAchievementsCache | None = None, local_db: Path | None = None,
    api_key: str | None = None, connection_retries: int = 0, progress: Callable[[int], None] | None = None,
    console: int | None = None, base_url: str | None = None, max_cache_ttl_seconds: int | None = None,
    consoles: tuple[int, ...] | None = None,
) -> tuple[DatabaseMatch, ...]:
    '''Match a ROM through its candidate console inventories.'''
    if cache is None:
        if local_db is None:
            raise ValueError('A RetroAchievements cache directory is required')
        cache = RetroAchievementsCache(
            local_db, lambda: client(api_key, connection_retries=connection_retries, base_url=base_url),
            base_url=base_url, max_cache_ttl_seconds=max_cache_ttl_seconds,
        )
    target = retroachievements_target(rom)
    if target is None or target.META.ra_hash.NAME == 'Not Supported':
        return ()

    candidates = console_ids(target.META.platform, format_id=target.META.id)
    if console is not None:
        candidates = (console,) if console in candidates else ()
    if consoles is not None:
        candidates = tuple(candidate for candidate in candidates if candidate in consoles)
    if not candidates:
        return ()
    databases = tuple(console_database(cache, candidate, target.META.platform) for candidate in candidates)

    subject = MatchSubject(target)
    if progress is not None:
        progress(0)
    if target is not rom and (value := rom.hashes[HASH]):
        # The hash of a playlist is that of its target, and may be known already.
        target.hashes.preload((HashValue(view='rom', algorithm=HASH, value=value, size=0),))
    if progress is not None:
        subject.identifier(HASH)
        progress(1)

    matches = tuple(match for database in databases for match in database.match_subject(subject))
    if progress is not None:
        progress(2)
    return matches


__all__: Final = ('client', 'console_database', 'lookup')
