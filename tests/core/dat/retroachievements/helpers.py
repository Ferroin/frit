# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic RetroAchievements cache data used by core and frontend tests.'''

from typing import TYPE_CHECKING
lazy import json

lazy from urllib.parse import parse_qs, urlsplit

lazy from frit.core.dat.retroachievements.api import RetroAchievementsClient
lazy from frit.core.dat.retroachievements.cache import RetroAchievementsCache

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from frit.core.dat.retroachievements.api import Game


def seed_cache(root: Path, console: int, *games: Game) -> RetroAchievementsCache:
    '''Populate a cache through its public refresh operations using synthetic API responses.'''
    def transport(path: str, headers: Mapping[str, str]) -> bytes:
        url = urlsplit(path)
        if url.path.endswith('API_GetGameList.php'):
            response: object = [
                {
                    'ID': game.id, 'Title': game.title, 'ConsoleID': game.console_id, 'NumAchievements': game.achievements,
                    'Hashes': [item.md5 for item in game.hashes],
                }
                for game in games
            ]
        else:
            identifier = int(parse_qs(url.query)['i'][0])
            game = next(game for game in games if game.id == identifier)
            response = {'Results': [
                {'MD5': item.md5, 'Name': item.name or '', 'PatchUrl': item.patch_url or '', 'Labels': list(item.labels)}
                for item in game.hashes
            ]}
        return json.dumps(response).encode()

    cache = RetroAchievementsCache(root, lambda: RetroAchievementsClient('synthetic', transport=transport))
    cache.ensure_inventory(console, force=True)
    for game in games:
        cache.details(console, game.id)
    return cache
