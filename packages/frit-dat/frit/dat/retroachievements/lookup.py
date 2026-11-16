# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared RetroAchievements lookup and source selection for frontends.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.dat.formats.ra_json',
    'frit.dat.retroachievements.api',
    'frit.dat.retroachievements.consoles',
    'frit.dat.retroachievements.database',
    'typing',
)

from typing import TYPE_CHECKING

from frit.dat.formats.ra_json import RetroAchievementsSnapshot

from .api import Console, RetroAchievementsClient
from .consoles import console_id
from .database import RetroAchievementsLive

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.core.rom.base import ROM
    from frit.dat.match import DatabaseMatch


def client(api_key: str | None) -> RetroAchievementsClient:
    '''Create a rate-limited client, or explain how to obtain the required key.'''
    if not api_key:
        raise ValueError(
            'A RetroAchievements API key is required. Obtain one from '
            'https://retroachievements.org/settings?tab=applications '
            'and set retroachievements.api-key or --api-key.'
        )
    return RetroAchievementsClient(api_key).limited(2, 1)


def default_source(local_db: Path) -> str:
    '''Prefer local data when at least one numerical console directory exists.'''
    return 'local' if local_db.is_dir() and any(p.is_dir() and p.name.isdecimal() for p in local_db.iterdir()) else 'remote'


def lookup(rom: ROM, /, *, local_db: Path, source: str | None = None, api_key: str | None = None) -> tuple[DatabaseMatch, ...]:
    '''Match a ROM against its console's local snapshot or live game database.

       Missing local console snapshots return no matches. Invalid snapshots
       and failed API requests raise their original errors; there is no
       automatic fallback to remote access for a local lookup.'''
    source = default_source(local_db) if source is None else source
    if source not in ('local', 'remote'):
        raise ValueError('source must be remote or local')
    remote = client(api_key) if source == 'remote' else None
    console = console_id(rom.META.platform)
    if console is None or rom.META.ra_hash.NAME == 'Not Supported':
        return ()
    if remote is not None:
        return RetroAchievementsLive(remote, Console(id=console, name=rom.META.platform)).match(rom)
    if not local_db.is_dir():
        raise ValueError(f'Local RetroAchievements database directory does not exist: {local_db}')
    index = local_db / str(console) / 'index.json'
    if not index.exists():
        return ()
    return RetroAchievementsSnapshot(index).match(rom)


__all__: Final = ('client', 'default_source', 'lookup')
