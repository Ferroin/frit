# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.databases.retroachievements.'''

from typing import TYPE_CHECKING, Any, Final, cast

import pytest

from frit.core.dat.databases import FRIT_PLUGINS, retroachievements as dbra
from frit.core.dat.databases.retroachievements import RetroAchievementsDatabaseConfig, RetroAchievementsDatabasePlugin, RetroAchievementsFetchOptions
from frit.core.dat.plugin import DatabaseConfigError
from frit.core.dat.retroachievements.api import HTTPReply, RetroAchievementsClient

if TYPE_CHECKING:
    from pathlib import Path

_KEY: Final = 'k' * 4
_OTHER_KEY: Final = 'o' * 4


def _plugin(tmp_path: Path, **options: object) -> RetroAchievementsDatabasePlugin:
    return RetroAchievementsDatabasePlugin(RetroAchievementsDatabaseConfig(state_dir=tmp_path / 'state', **cast('dict[str, Any]', options)))


def test_registered() -> None:
    '''The plugin MUST be provided by the built-in database module, with remote access.'''
    assert FRIT_PLUGINS['retroachievements'] is RetroAchievementsDatabasePlugin
    info = RetroAchievementsDatabasePlugin.DB_INFO
    assert (info.db_id, info.dat_format, info.remote) == ('retroachievements', 'sqlite', True)
    assert set(RetroAchievementsDatabasePlugin.META.config_requirements) == {'api_key'}


@pytest.mark.parametrize('options', [
    {'api_key': 1},
    {'max_outstanding_requests': 0},
    {'max_outstanding_requests': True},
    {'max_outstanding_requests': 1.5},
    {'requests_per_second': 0},
    {'requests_per_second': 65},
    {'requests_per_second': float('nan')},
    {'requests_per_second': True},
    {'requests_per_second': '1'},
    {'max_cache_ttl_seconds': -1},
    {'max_cache_ttl_seconds': True},
    {'consoles': []},
    {'consoles': 4},
    {'consoles': [True]},
    {'consoles': [-1]},
    {'consoles': ['4']},
])
def test_config_validation(options: dict[str, object]) -> None:
    '''Invalid options MUST be rejected.'''
    with pytest.raises(TypeError):
        RetroAchievementsDatabaseConfig(**cast('dict[str, Any]', options))


def test_config_defaults() -> None:
    '''Rates given as integers MUST be stored as floats, and the API key MUST NOT be shown.'''
    hidden = 'hidden-' * 2
    config = RetroAchievementsDatabaseConfig(api_key=hidden, requests_per_second=2)
    assert config.requests_per_second == 2.0 and isinstance(config.requests_per_second, float)
    assert hidden not in repr(config)
    assert RetroAchievementsDatabaseConfig(consoles=cast('tuple[int, ...]', [12, 4, 12])).consoles == (4, 12)


@pytest.mark.parametrize(('values', 'consoles'), [
    (('4',), (4,)),
    (('4, 10 - 12', '11', '2'), (2, 4, 10, 11, 12)),
    (('0-0',), (0,)),
])
def test_match_options(values: tuple[str, ...], consoles: tuple[int, ...]) -> None:
    '''Match values MUST select the consoles given as comma-separated IDs and inclusive ranges.'''
    assert RetroAchievementsDatabasePlugin.match_options(values) == {'consoles': consoles}


@pytest.mark.parametrize(('value', 'message'), [
    ('', 'Expected a console ID'),
    ('4,', 'Expected a console ID'),
    ('NES', 'Expected a console ID'),
    ('-4', 'Expected a console ID'),
    ('1-2-3', 'Expected a console ID'),
    ('1' * 5000, 'Expected a console ID'),
    ('12-10', 'at least its start'),
    ('0-65536', 'at most 65536'),
])
def test_invalid_match_options(value: str, message: str) -> None:
    '''Invalid console selections MUST be rejected.'''
    with pytest.raises(DatabaseConfigError, match=message):
        RetroAchievementsDatabasePlugin.match_options((value,))

    assert RetroAchievementsDatabasePlugin.match_options(('0-65535',))['consoles'] == tuple(range(0x1_0000))


def test_client_requires_key(tmp_path: Path) -> None:
    '''Fetching and remote access MUST require an API key.'''
    plugin = _plugin(tmp_path)

    with pytest.raises(DatabaseConfigError, match='API key'):
        plugin.fetch()

    with pytest.raises(DatabaseConfigError, match='API key'):
        plugin.remote_collection


def test_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Clients MUST use the configured or given key, the configured base URL, and the shared lookup limiter by default.'''
    calls: list[tuple[str | None, dict[str, object]]] = []

    def make(api_key: str | None, **kwargs: object) -> object:
        calls.append((api_key, kwargs))
        return 'client'

    monkeypatch.setattr(dbra, 'client', make)
    assert _plugin(tmp_path, api_key=_KEY, source_url='https://ra.invalid/').client() == 'client'
    _plugin(tmp_path, api_key=_KEY).client(api_key=_OTHER_KEY, shared_limit=False, connection_retries=2)
    assert calls == [
        (_KEY, {'shared_limit': True, 'connection_retries': 0, 'base_url': 'https://ra.invalid/'}),
        (_OTHER_KEY, {'shared_limit': False, 'connection_retries': 2, 'base_url': None}),
    ]


@pytest.mark.usefixtures('stub_ra_transport')
def test_fetch_and_populate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A fetch publishes complete inventories, and a one-off fetch preserves the selection.'''
    calls: list[int] = []

    def request(
        self: RetroAchievementsClient, endpoint: str, *, last_modified: str | None = None, **params: int,
    ) -> tuple[HTTPReply, object]:
        if endpoint == 'API_GetConsoleIDs.php':
            return HTTPReply(body=b''), [{'ID': 1, 'Name': 'One'}, {'ID': 11, 'Name': 'Master System'}]
        console = params['i']
        calls.append(console)
        assert params == {'i': console, 'h': 1, 'f': 0, 'o': 0, 'c': 1000}
        return HTTPReply(body=b''), [{'ID': console, 'Title': f'Game {console}', 'Hashes': []}]

    monkeypatch.setattr(RetroAchievementsClient, 'request_cached', request)
    plugin = _plugin(tmp_path, api_key=_KEY)
    plugin.fetch()
    assert calls == [1, 11]
    assert plugin.cache().selection() == (1, 11)
    assert plugin.populated
    assert not plugin.needs_update
    assert not plugin.populate().updated
    collection = plugin.collection
    assert collection is not None
    assert [entry.name for database in collection for entry in database] == ['Game 1', 'Game 11']
    plugin.fetch(options=RetroAchievementsFetchOptions(console_ranges=(range(3, 4),)))
    assert calls == [1, 11, 3]
    assert plugin.cache().selection() == (1, 11)
    assert plugin.cache().inventory_exists(3)
