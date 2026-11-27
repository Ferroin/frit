# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for RetroAchievements MCP tools.'''

from typing import TYPE_CHECKING
lazy import base64
lazy import importlib

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from frit.config import Config
lazy from frit.core.dat.retroachievements.api import Console, Game, GameHash
lazy from frit.core.dat.retroachievements.snapshot import Snapshot, write_snapshot
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.frontend.mcp.tools import create_tools

from .helpers import IN_PROCESS

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def test_ra_tools(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Base64 tools MUST return hashes and matching game records using configured local data.'''
    path = get_test_data('synthetic.sms')
    data = base64.b64encode(path.read_bytes()).decode()
    md5 = SMSModern(path).hashes['retroachievements_hash']
    tools = create_tools(Config.model_validate({'version': 0, 'concurrency': {'workers': 0}, 'retroachievements': {'local-db': str(tmp_path)}}))
    args = {'data': data, 'filename': 'game.sms'}
    assert tools['ra_hash'](**args) == {'result': md5}
    game = Game(id=42, title='Synthetic Game', console_id=11, hashes=(GameHash(md5=md5),))
    write_snapshot(Snapshot(console=Console(id=11, name='Master System'), created='2026-01-01', games=(game,)), tmp_path)
    result = tools['ra_lookup'](**args)['result']
    assert result['matched'] is True
    assert result['matches'][0]['details']['game_id'] == 42
    with pytest.raises(ToolError, match='https://retroachievements.org/settings'):
        tools['ra_lookup'](**args, source='remote')
    with pytest.raises(ToolError, match='source must'):
        tools['ra_lookup'](**args, source='invalid')
    for name in ('ra_hash', 'ra_lookup'):
        with pytest.raises(ToolError, match='Invalid base64'):
            tools[name](data='!', filename='game.sms')


@pytest.mark.parametrize('source', (None, 'local'))
def test_lookup_without_database_or_key(source: str | None, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Lookup MUST report missing sources when no API key or local snapshots are available.'''
    local_db = tmp_path / 'ra_db'
    config = Config.model_validate({
        'version': 0,
        'concurrency': IN_PROCESS,
        'retroachievements': {'local-db': str(local_db)},
    })
    tools = create_tools(config)
    data = base64.b64encode(get_test_data('synthetic.sms').read_bytes()).decode('ascii')

    with pytest.raises(ToolError, match='No local RetroAchievements database or web API key'):
        tools['ra_lookup'](data=data, filename='game.sms', source=source)

    (local_db / '11').mkdir(parents=True)
    (local_db / 'unrelated.txt').touch()
    with pytest.raises(ToolError, match='No local RetroAchievements database or web API key'):
        tools['ra_lookup'](data=data, filename='game.sms', source=source)

    write_snapshot(Snapshot(console=Console(id=11, name='Master System'), created='2026-01-01', games=()), local_db)
    assert tools['ra_lookup'](data=data, filename='game.sms', source=source) == {
        'result': {'matched': False, 'matches': [], 'errors': []},
    }


@pytest.mark.parametrize('override', (True, False))
def test_key_override(override: bool, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''MCP lookup MUST pass the selected source, configured path, and overriding key.'''
    module = importlib.import_module('frit.core.dat.retroachievements.lookup')
    recorded: list[dict[str, object]] = []

    def lookup(rom: object, **kwargs: object) -> tuple[()]:
        recorded.append(kwargs)
        return ()
    monkeypatch.setattr(module, 'lookup', lookup)
    config = Config.model_validate({'version': 0, 'concurrency': {'workers': 0}, 'retroachievements': {'api-key': 'config-key'}})
    tools = create_tools(config)
    data = base64.b64encode(get_test_data('synthetic.sms').read_bytes()).decode()
    result = tools['ra_lookup'](data=data, filename='game.sms', source='remote', api_key='override-key' if override else None, console=11)
    assert result == {'result': {'matched': False, 'matches': [], 'errors': []}}
    assert recorded == [{'source': 'remote', 'local_db': config.retroachievements.local_db,
                         'api_key': 'override-key' if override else 'config-key', 'console': 11}]  # pragma: allowlist secret


def test_unsupported_hash() -> None:
    '''The hash tool MUST reject formats whose RA hash is unsupported.'''
    data = base64.b64encode(b'\x00\xe0').decode()
    with pytest.raises(ToolError, match='not supported by RetroAchievements'):
        create_tools(Config(version=0, concurrency=IN_PROCESS))['ra_hash'](data=data, filename='game.ch8', format='chip8-bytecode')


def test_hash_error(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors computing a hash MUST be returned as tool errors.'''
    def fail(rom: object) -> None:
        raise OSError('synthetic hash failure')

    monkeypatch.setattr(SMSModern, 'hashes', property(fail))
    data = base64.b64encode(get_test_data('synthetic.sms').read_bytes()).decode()
    with pytest.raises(ToolError, match='synthetic hash failure'):
        create_tools(Config(version=0, concurrency=IN_PROCESS))['ra_hash'](data=data, filename='game.sms')


def test_playlist_does_not_read_server_files(get_test_data: Callable[[str], Path]) -> None:
    '''An uploaded playlist MUST NOT open another file on the MCP server.'''
    target = get_test_data('synthetic.sms')
    data = base64.b64encode(f'{target}\n'.encode()).decode()
    tools = create_tools(Config(version=0, concurrency=IN_PROCESS))
    assert tools['ra_hash'](data=data, filename='game.m3u') == {'result': ''}
