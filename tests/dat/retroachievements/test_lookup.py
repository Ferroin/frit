# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for shared RetroAchievements source selection and lookup.'''

from typing import TYPE_CHECKING
lazy import importlib

import pytest

lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.types.exceptions import FRITException
lazy from frit.dat.retroachievements.api import Console
lazy from frit.dat.retroachievements.lookup import client as make_client, default_source, lookup
lazy from frit.dat.retroachievements.snapshot import Snapshot, write_snapshot

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.dat.retroachievements.api import RetroAchievementsClient

    from .conftest import FakeAPI


def test_sources(tmp_path: Path) -> None:
    '''Only numerical console directories MUST select the local source.'''
    root = tmp_path / 'db'
    assert default_source(root) == 'remote'
    root.mkdir()
    assert default_source(root) == 'remote'
    (root / 'notes').mkdir()
    (root / '25').write_text('not a directory')
    assert default_source(root) == 'remote'
    (root / '11').mkdir()
    assert default_source(root) == 'local'


def test_client() -> None:
    '''Missing credentials MUST explain how to obtain a key, and created clients MUST share a rate limiter.'''
    with pytest.raises(ValueError, match='https://retroachievements.org/settings'):
        make_client(None)
    first = make_client('synthetic-key')
    second = make_client('synthetic-key')
    assert 'hidden' in repr(first)
    module = importlib.import_module('frit.dat.retroachievements.lookup')
    assert module._RATE_LIMITER is not None
    assert first is not second


def test_lookup(
    tmp_path: Path, get_test_data: Callable[[str], Path], client: RetroAchievementsClient,
    fake_api: FakeAPI, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Remote and local lookups MUST identify the same game with hash details.'''
    rom = SMSModern(get_test_data('synthetic.sms'), autopatch=False)
    md5 = rom.hashes['retroachievements_hash']
    fake_api.responses[('API_GetGameList.php', '11')] = [
        {'ID': 42, 'Title': 'Synthetic Game', 'ConsoleID': 11, 'NumAchievements': 3, 'Points': 25, 'Hashes': [md5]},
    ]
    fake_api.responses[('API_GetGameHashes.php', '42')] = {'Results': [{'MD5': md5, 'Name': 'Synthetic.sms'}]}
    module = importlib.import_module('frit.dat.retroachievements.lookup')
    monkeypatch.setattr(module, 'client', lambda key, *, connection_retries=0: client)
    completed: list[int] = []
    remote = lookup(rom, local_db=tmp_path, source='remote', api_key='test-api-key', progress=completed.append)
    assert completed == [0, 1, 2]
    assert len(remote) == 1
    assert remote[0].details['game_id'] == 42
    assert remote[0].details['hash_name'] == 'Synthetic.sms'
    games = client.games(11)
    write_snapshot(Snapshot(console=Console(id=11, name='Master System'), created='2026-01-01', games=games), tmp_path)
    local = lookup(rom, local_db=tmp_path)
    assert local[0].entry.name == remote[0].entry.name
    with pytest.raises(ValueError, match='directory does not exist'):
        lookup(rom, local_db=tmp_path / 'missing', source='local')
    assert lookup(rom, local_db=tmp_path / '11', source='local') == ()
    with pytest.raises(ValueError, match='source must'):
        lookup(rom, local_db=tmp_path, source='invalid')
    (tmp_path / '11' / 'index.json').write_text('{}')
    with pytest.raises(FRITException, match='snapshot'):
        lookup(rom, local_db=tmp_path, source='local')


@pytest.mark.parametrize('unsupported_hash', (True, False))
def test_unsupported(unsupported_hash: bool, tmp_path: Path) -> None:
    '''Unmapped platforms and unsupported hashes MUST produce no matches without reading ROM data.'''
    from types import SimpleNamespace
    from typing import cast

    from frit.core.rom.base import ROM
    rom = cast(ROM, SimpleNamespace(META=SimpleNamespace(
        platform='Sega Master System / Mark III' if unsupported_hash else 'Unknown',
        ra_hash=SimpleNamespace(NAME='Not Supported'),
    )))
    assert lookup(rom, local_db=tmp_path, source='local') == ()
