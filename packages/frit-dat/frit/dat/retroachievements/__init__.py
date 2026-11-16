# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Game identification for RetroAchievements.

   ROMs are identified by their RetroAchievements hash against the games for
   the RetroAchievements console their platform maps to, as given by
   frit.dat.retroachievements.consoles.CONSOLE_IDS. Games are read either
   live from the RetroAchievements web API with RetroAchievementsLive, or
   from snapshot directories prepared from the API with prepare_dump(), which are
   loaded from their index files as frit.dat.formats.ra_json.RetroAchievementsSnapshot databases.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.dat.retroachievements.api',
    'frit.dat.retroachievements.consoles',
    'frit.dat.retroachievements.database',
    'frit.dat.retroachievements.snapshot',
    'typing',
)

from typing import TYPE_CHECKING

from .api import Console, Game, GameHash, RateLimiter, RetroAchievementsClient, RetroAchievementsError
from .consoles import CONSOLE_IDS, console_id
from .database import RetroAchievementsDatabase, RetroAchievementsLive
from .snapshot import Snapshot, prepare_dump, read_snapshot, write_snapshot

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'CONSOLE_IDS',
    'Console',
    'Game',
    'GameHash',
    'RateLimiter',
    'RetroAchievementsClient',
    'RetroAchievementsDatabase',
    'RetroAchievementsError',
    'RetroAchievementsLive',
    'Snapshot',
    'console_id',
    'prepare_dump',
    'read_snapshot',
    'write_snapshot',
)
