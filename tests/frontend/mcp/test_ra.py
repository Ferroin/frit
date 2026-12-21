# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for RetroAchievements MCP tools.'''

from typing import TYPE_CHECKING
lazy import base64
lazy import importlib

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

from tests.core.dat.retroachievements.helpers import seed_cache
lazy from frit.config import Config, load_plugin_modules
lazy from frit.core.dat.retroachievements.api import Game, GameHash
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.frontend.mcp.tools import create_tools

from .helpers import IN_PROCESS

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _config(tmp_path: Path, **options: object) -> Config:
    '''Return a configuration using `local_db` as the local RetroAchievements database, and load its plugin modules.

       `options` are the other options of the retroachievements database plugin.'''
    config = Config.model_validate({
        'version': 1,
        'concurrency': IN_PROCESS,
        'state-dir': str(tmp_path / 'state'),
        'plugins': {'frit.core.dat.databases': {'retroachievements': options}},
    })
    load_plugin_modules(config)
    return config


@pytest.fixture(autouse=True)
def _databases(database_manager: object) -> None:
    '''Configure the database plugins for each test separately.'''


def test_ra_tools(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Base64 tools MUST return hashes and matching game records using configured local data.'''
    path = get_test_data('synthetic.sms')
    data = base64.b64encode(path.read_bytes()).decode()
    md5 = SMSModern(path).hashes['retroachievements_hash']
    tools = create_tools(_config(tmp_path))
    args = {'data': data, 'filename': 'game.sms'}
    assert tools['ra_hash'](**args) == {'result': md5}
    game = Game(id=42, title='Synthetic Game', console_id=11, hashes=(GameHash(md5=md5),))
    seed_cache(tmp_path / 'state' / 'retroachievements' / 'dats', 11, game)
    result = tools['ra_lookup'](**args)['result']
    assert result['matched'] is True
    assert result['matches'][0]['details']['game_id'] == 42
    for name in ('ra_hash', 'ra_lookup'):
        with pytest.raises(ToolError, match='Invalid base64'):
            tools[name](data='!', filename='game.sms')


def test_lookup_without_database_or_key(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A cold cache MUST report missing credentials.'''
    tools = create_tools(_config(tmp_path))
    data = base64.b64encode(get_test_data('synthetic.sms').read_bytes()).decode('ascii')
    with pytest.raises(ToolError, match='A RetroAchievements API key is required'):
        tools['ra_lookup'](data=data, filename='game.sms')
    seed_cache(tmp_path / 'state' / 'retroachievements' / 'dats', 11)
    assert tools['ra_lookup'](data=data, filename='game.sms') == {'result': {'matched': False, 'matches': [], 'filtered': 0, 'errors': []}}


@pytest.mark.parametrize('override', (True, False))
def test_key_override(override: bool, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''MCP lookup MUST pass the selected source, configured path, and overriding key.'''
    module = importlib.import_module('frit.core.dat.retroachievements.lookup')
    plugin_module = importlib.import_module('frit.core.dat.databases.retroachievements')
    recorded: list[dict[str, object]] = []

    def open_cache(self: object, *, api_key: str | None = None) -> str:
        return api_key or 'config-key'

    def lookup(rom: object, **kwargs: object) -> tuple[()]:
        recorded.append(kwargs)
        return ()

    monkeypatch.setattr(plugin_module.RetroAchievementsDatabasePlugin, 'cache', open_cache)
    monkeypatch.setattr(module, 'lookup', lookup)
    tools = create_tools(_config(tmp_path, api_key='config-key', source_url='https://ra.invalid'))
    data = base64.b64encode(get_test_data('synthetic.sms').read_bytes()).decode()
    result = tools['ra_lookup'](data=data, filename='game.sms', api_key='override-key' if override else None, console=11)
    assert result == {'result': {'matched': False, 'matches': [], 'filtered': 0, 'errors': []}}
    assert recorded == [{'cache': 'override-key' if override else 'config-key', 'console': 11, 'consoles': None}]


def test_unsupported_hash() -> None:
    '''The hash tool MUST reject formats whose RA hash is unsupported.'''
    data = base64.b64encode(b'\x00\xe0').decode()
    with pytest.raises(ToolError, match='not supported by RetroAchievements'):
        create_tools(Config(version=1, concurrency=IN_PROCESS))['ra_hash'](data=data, filename='game.ch8', format='chip8-bytecode')


def test_hash_error(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors computing a hash MUST be returned as tool errors.'''
    def fail(rom: object) -> None:
        raise OSError('synthetic hash failure')

    monkeypatch.setattr(SMSModern, 'hashes', property(fail))
    data = base64.b64encode(get_test_data('synthetic.sms').read_bytes()).decode()
    with pytest.raises(ToolError, match='synthetic hash failure'):
        create_tools(Config(version=1, concurrency=IN_PROCESS))['ra_hash'](data=data, filename='game.sms')


def test_playlist_does_not_read_server_files(get_test_data: Callable[[str], Path]) -> None:
    '''An uploaded playlist MUST NOT open another file on the MCP server.'''
    target = get_test_data('synthetic.sms')
    data = base64.b64encode(f'{target}\n'.encode()).decode()
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    with pytest.raises(ToolError, match='submit the media named by its first entry'):
        tools['ra_hash'](data=data, filename='game.m3u')


def test_local_playlist(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A server-local playlist MUST be followed, and one whose first entry is missing MUST be a tool error.'''
    target = get_test_data('synthetic.sms')
    expected = SMSModern(target, autopatch=False).hashes['retroachievements_hash']
    (tmp_path / 'game.sms').write_bytes(target.read_bytes())
    playlist = tmp_path / 'game.m3u'
    playlist.write_text('game.sms\n', encoding='utf-8')
    missing = tmp_path / 'missing.m3u'
    missing.write_text('missing.sms\n', encoding='utf-8')
    tools = create_tools(Config.model_validate({'version': 1, 'concurrency': IN_PROCESS, 'mcp': {'local-files': True}}))
    assert tools['ra_hash'](file_path=str(playlist)) == {'result': expected}
    with pytest.raises(ToolError, match='No RetroAchievements hash could be computed'):
        tools['ra_hash'](file_path=str(missing))
