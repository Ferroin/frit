# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.retroachievements.database.

   The RetroAchievements hash of a Master System ROM is the MD5 of the
   whole file, as computed by rcheevos for RC_CONSOLE_MASTER_SYSTEM (11).'''

from typing import TYPE_CHECKING
lazy import hashlib

lazy from shutil import copyfile

from frit.core.dat.retroachievements.api import Console, Game, GameHash
lazy from frit.core.dat.match import MatchKind, MatchSubject
lazy from frit.core.dat.retroachievements.cache import RetroAchievementsCache
lazy from frit.core.dat.retroachievements.database import RetroAchievementsCached, game_entry, game_support
lazy from frit.core.dat.types import SupportStatus
lazy from frit.core.formats.sega.sms import SMSModern

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    import pytest

    from frit.core.dat.retroachievements.api import RetroAchievementsClient
    from frit.core.rom.base import ROM

    from .conftest import FakeAPI

MASTER_SYSTEM: Final = Console(id=11, name='Master System')


def _rom(get_test_data: Callable[[str], Path], tmp_path: Path) -> tuple[ROM, str]:
    path = tmp_path / 'game.sms'
    copyfile(get_test_data('synthetic.sms'), path)
    return SMSModern(path), hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()


def test_game_support() -> None:
    '''Games MUST be supported only with achievements, and hashes requiring a patch MUST be unsupported.'''
    game = Game(id=1, title='Game', console_id=11, achievements=10)

    assert game_support(game) is SupportStatus.SUPPORTED
    assert game_support(game, GameHash(md5='0')) is SupportStatus.SUPPORTED
    assert game_support(game, GameHash(md5='0', patch_url='https://example.invalid/patch.zip')) is SupportStatus.UNSUPPORTED
    assert game_support(Game(id=1, title='Game', console_id=11)) is SupportStatus.NO_CONTENT
    assert game_support(Game(id=1, title='Game', console_id=11), GameHash(md5='0', patch_url='x')) is SupportStatus.NO_CONTENT


def test_game_entry() -> None:
    '''Games MUST become entries with one file per hash, identified by the game ID.'''
    entry = game_entry(Game(
        id=42, title='Game', console_id=11, achievements=3, leaderboards=1, points=25, modified='2026-01-01 00:00:00',
        hashes=(GameHash(md5='aa', name='Game.sms', labels=('nointro',)), GameHash(md5='bb', patch_url='https://example.invalid/p.zip')),
    ))

    assert entry.name == 'Game'
    assert entry.identifiers == {'game_id': '42'}
    assert entry.support is SupportStatus.SUPPORTED
    assert entry.extra == {'console_id': 11, 'achievements': 3, 'leaderboards': 1, 'points': 25, 'modified': '2026-01-01 00:00:00'}
    assert [(item.name, item.hashes, item.support) for item in entry.items] == [
        ('Game.sms', {'retroachievements_hash': 'aa'}, SupportStatus.SUPPORTED),
        ('bb', {'retroachievements_hash': 'bb'}, SupportStatus.UNSUPPORTED),
    ]
    assert entry.items[0].extra == {'labels': ('nointro',), 'patch_url': None}


def _games(md5: str) -> list[dict[str, object]]:
    return [
        {'ID': 1, 'Title': 'Supported', 'ConsoleID': 11, 'NumAchievements': 20, 'NumLeaderboards': 2, 'Points': 100, 'Hashes': [md5]},
        {'ID': 2, 'Title': 'Patched', 'ConsoleID': 11, 'NumAchievements': 5, 'Hashes': [md5.upper()]},
        {'ID': 3, 'Title': 'Empty', 'ConsoleID': 11, 'NumAchievements': 0, 'Hashes': [md5]},
        {'ID': 4, 'Title': 'Other', 'ConsoleID': 11, 'NumAchievements': 1, 'Hashes': ['0' * 32]},
    ]


def test_cached(client: RetroAchievementsClient, fake_api: FakeAPI, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Live databases MUST match ROMs by their RetroAchievements hash, requesting the hash details of matched games once.'''
    rom, md5 = _rom(get_test_data, tmp_path)
    fake_api.responses[('API_GetGameList.php', '11')] = _games(md5)
    fake_api.responses[('API_GetGameHashes.php', '1')] = {'Results': [{'MD5': md5, 'Name': 'Supported.sms', 'Labels': ['nointro']}]}
    fake_api.responses[('API_GetGameHashes.php', '2')] = {'Results': [{'MD5': md5, 'PatchUrl': 'https://example.invalid/fix.zip'}]}
    fake_api.responses[('API_GetGameHashes.php', '3')] = {'Results': []}
    database = RetroAchievementsCached(RetroAchievementsCache(tmp_path, lambda: client), MASTER_SYSTEM)

    assert fake_api.requests == []
    assert database.console is MASTER_SYSTEM
    assert database.name == 'RetroAchievements - Master System'
    assert database._fallback_name == database.name
    assert database.metadata.extra == {'console_id': 11}
    assert [game.title for game in database.games] == ['Supported', 'Patched', 'Empty', 'Other']

    subject = MatchSubject(rom)
    matches = database.match_subject(subject)
    assert [match.details for match in database.match_hash(md5.upper())] == [match.details for match in matches]
    assert database.match_hash('1' * 32) == ()

    assert [(m.entry.name, m.kind, m.support, m.identifiers) for m in matches] == [
        ('Supported', MatchKind.IDENTIFIER, SupportStatus.SUPPORTED, frozenset({'retroachievements_hash'})),
        ('Patched', MatchKind.IDENTIFIER, SupportStatus.UNSUPPORTED, frozenset({'retroachievements_hash'})),
        ('Empty', MatchKind.IDENTIFIER, SupportStatus.NO_CONTENT, frozenset({'retroachievements_hash'})),
    ]
    assert matches[0].details == {
        'game_id': 1, 'achievements': 20, 'leaderboards': 2, 'points': 100,
        'hash_name': 'Supported.sms', 'labels': ('nointro',), 'patch_url': None, 'patch_required': False,
    }
    assert matches[1].details['patch_url'] == 'https://example.invalid/fix.zip'
    assert matches[1].details['patch_required'] is True
    assert matches[2].details['hash_name'] is None
    assert [request for request in fake_api.requests if request[0] == 'API_GetGameHashes.php'] == [
        ('API_GetGameHashes.php', {'i': '1'}),
        ('API_GetGameHashes.php', {'i': '2'}),
        ('API_GetGameHashes.php', {'i': '3'}),
    ]
    assert len([request for request in fake_api.requests if request[0] == 'API_GetGameList.php']) == 1


def test_target_keeps_selected_hashes(
    client: RetroAchievementsClient, get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The subject made for the target of a playlist MUST use the hashes selected for the playlist.'''
    rom, _ = _rom(get_test_data, tmp_path)
    target, _ = _rom(get_test_data, tmp_path)
    monkeypatch.setattr('frit.core.dat.retroachievements.database.retroachievements_target', lambda _rom: target)
    database = RetroAchievementsCached(RetroAchievementsCache(tmp_path, lambda: client), MASTER_SYSTEM)
    subject = database._target_subject(MatchSubject(rom, ('sha512', 'md5')))

    assert subject is not None
    assert subject.rom is target
    assert subject.hashes == ('sha512', 'md5')


def test_recorded_hashes(client: RetroAchievementsClient, fake_api: FakeAPI, tmp_path: Path) -> None:
    '''The recorded identifiers MUST be known without fetching any games.'''
    database = RetroAchievementsCached(RetroAchievementsCache(tmp_path, lambda: client), MASTER_SYSTEM)

    assert database.recorded_hashes == {'retroachievements_hash'}
    assert fake_api.requests == []


def test_cached_other_console(client: RetroAchievementsClient, fake_api: FakeAPI, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs for platforms of other consoles MUST NOT match, even if their hash does.'''
    rom, md5 = _rom(get_test_data, tmp_path)
    fake_api.responses[('API_GetGameList.php', '4')] = _games(md5)

    assert RetroAchievementsCached(RetroAchievementsCache(tmp_path, lambda: client), Console(id=4, name='Game Boy')).match(rom) == ()
    assert fake_api.requests == []


def test_cached_name_matches(client: RetroAchievementsClient, fake_api: FakeAPI, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Matches without a matched hash MUST have only the details of the game.'''
    rom, _ = _rom(get_test_data, tmp_path)
    fake_api.responses[('API_GetGameList.php', '11')] = [{'ID': 9, 'Title': 'game', 'NumAchievements': 1, 'Hashes': []}]
    matches = RetroAchievementsCached(RetroAchievementsCache(tmp_path, lambda: client), MASTER_SYSTEM).match(rom, minimum=MatchKind.NAME)

    assert [(m.kind, m.support) for m in matches] == [(MatchKind.NAME, SupportStatus.SUPPORTED)]
    assert matches[0].details == {'game_id': 9, 'achievements': 1, 'leaderboards': 0, 'points': 0}


def test_cached_concurrent_requests_deduplicated(
    client: RetroAchievementsClient,
    fake_api: FakeAPI,
    get_test_data: Callable[[str], Path],
    tmp_path: Path,
) -> None:
    '''Concurrent matches on RetroAchievementsCached MUST fetch games and per-game hash details once.'''
    from threading import Barrier, Thread

    rom, md5 = _rom(get_test_data, tmp_path)
    fake_api.responses[('API_GetGameList.php', '11')] = _games(md5)
    fake_api.responses[('API_GetGameHashes.php', '1')] = {'Results': [{'MD5': md5, 'Name': 'Supported.sms'}]}
    fake_api.responses[('API_GetGameHashes.php', '2')] = {'Results': [{'MD5': md5}]}
    fake_api.responses[('API_GetGameHashes.php', '3')] = {'Results': []}
    database = RetroAchievementsCached(RetroAchievementsCache(tmp_path, lambda: client), MASTER_SYSTEM)
    subject = MatchSubject(rom)
    barrier = Barrier(4)
    results: list[int] = []

    def worker() -> None:
        barrier.wait()
        results.append(len(database.match_subject(subject)))

    threads = [Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results == [3, 3, 3, 3]
    assert len([r for r in fake_api.requests if r[0] == 'API_GetGameList.php']) == 1
    assert len([r for r in fake_api.requests if r[0] == 'API_GetGameHashes.php']) == 3
