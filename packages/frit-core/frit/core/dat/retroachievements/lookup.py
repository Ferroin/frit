# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared RetroAchievements lookup and source selection for frontends.'''

from typing import TYPE_CHECKING

lazy from frit.core.dat.formats.ra_json import RetroAchievementsSnapshot
lazy from frit.core.dat.match import MatchSubject
lazy from frit.core.formats._playlist import retroachievements_target

from .api import DEFAULT_REQUEST_RATE, RateLimiter
lazy from .api import DEFAULT_TIMEOUT, Console, RetroAchievementsClient, _https_transport
lazy from .consoles import console_ids
lazy from .database import HASH, RetroAchievementsLive
lazy from .snapshot import INDEX, active_consoles

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.dat.match import DatabaseMatch
    from frit.core.rom.base import ROM

    from .database import RetroAchievementsDatabase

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


def default_source(local_db: Path) -> str:
    '''Prefer local data when at least one active console directory exists.'''
    if not local_db.is_dir():
        return 'remote'
    active = active_consoles(local_db)
    if active is None:
        found = any(path.is_dir() and path.name.isdecimal() for path in local_db.iterdir())
    else:
        found = any((local_db / str(console) / INDEX).is_file() for console in active)
    return 'local' if found else 'remote'


def console_database(
    console: int, platform: str, /, *, local_db: Path, remote: RetroAchievementsClient | None,
) -> RetroAchievementsDatabase | None:
    '''Open the console's live database or local snapshot, if one is available.'''
    if remote is not None:
        return RetroAchievementsLive(remote, Console(id=console, name=_CONSOLE_NAMES.get(console, platform)))
    if not local_db.is_dir():
        raise ValueError(f'Local RetroAchievements database directory does not exist: {local_db}')
    active = active_consoles(local_db)
    if active is not None and console not in active:
        return None
    index = local_db / str(console) / INDEX
    return RetroAchievementsSnapshot(index) if index.exists() else None


def lookup(
    rom: ROM, /, *, local_db: Path, source: str | None = None, api_key: str | None = None, connection_retries: int = 0,
    progress: Callable[[int], None] | None = None, console: int | None = None, base_url: str | None = None,
) -> tuple[DatabaseMatch, ...]:
    '''Match a ROM against its console's local snapshot or live game database.

       Remote clients are created as described for client(), with `api_key`
       and `base_url`. An explicit console ID restricts lookup to that
       candidate. Missing local console snapshots return no matches. Invalid
       snapshots and failed API requests raise their original errors; there
       is no automatic fallback to remote access for a local lookup.

       If given, progress receives the number of completed stages before
       hashing, before querying, and after matching. If there is no
       database to query, no progress is reported.'''
    source = default_source(local_db) if source is None else source
    if source not in ('local', 'remote'):
        raise ValueError('source must be remote or local')
    remote = client(api_key, connection_retries=connection_retries, base_url=base_url) if source == 'remote' else None
    target = retroachievements_target(rom)
    if target is None or target.META.ra_hash.NAME == 'Not Supported':
        return ()

    candidates = console_ids(target.META.platform, format_id=target.META.id)
    if console is not None:
        candidates = (console,) if console in candidates else ()
    if not candidates:
        return ()

    databases = tuple(
        database for candidate in candidates
        if (database := console_database(candidate, target.META.platform, local_db=local_db, remote=remote)) is not None
        and database.console.id == candidate
    )
    if not databases:
        return ()

    subject = MatchSubject(target)
    if progress is not None:
        progress(0)
        subject.identifier(HASH)
        progress(1)

    matches = tuple(match for database in databases for match in database.match_subject(subject))
    if progress is not None:
        progress(2)
    return matches


__all__: Final = ('client', 'console_database', 'default_source', 'lookup')
