# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.databases.retroachievements.'''

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier
from typing import TYPE_CHECKING, Any, Final, cast

import pytest

from frit.core.dat.databases import FRIT_PLUGINS, retroachievements as dbra
from frit.core.dat.databases.retroachievements import RetroAchievementsDatabaseConfig, RetroAchievementsDatabasePlugin, RetroAchievementsFetchOptions
from frit.core.dat.plugin import DatabaseConfigError, FetchOptions, ProgressUnit
from frit.core.dat.retroachievements.api import Console, Game, GameHash, RetroAchievementsClient, RetroAchievementsError
from frit.core.dat.retroachievements.database import RetroAchievementsLive
from frit.core.dat.retroachievements.snapshot import Snapshot, write_snapshot

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import Self

_MD5: Final = '0' * 31 + '1'
_KEY: Final = 'k' * 4
_OTHER_KEY: Final = 'o' * 4


class _Step:
    __slots__ = ('closed', 'label', 'updates')

    def __init__(self: Self, label: str) -> None:
        self.label = label
        self.updates: list[tuple[int, int | None]] = []
        self.closed = False

    def advance(self: Self, count: int = 1, /) -> None:
        raise AssertionError('unexpected advance')

    def update(self: Self, completed: int, total: int | None, /) -> None:
        self.updates.append((completed, total))


def _plugin(tmp_path: Path, **options: object) -> RetroAchievementsDatabasePlugin:
    return RetroAchievementsDatabasePlugin(RetroAchievementsDatabaseConfig(state_dir=tmp_path / 'state', **cast('dict[str, Any]', options)))


def test_registered() -> None:
    '''The plugin MUST be provided by the built-in database module, with remote access.'''
    assert FRIT_PLUGINS['retroachievements'] is RetroAchievementsDatabasePlugin
    info = RetroAchievementsDatabasePlugin.DB_INFO
    assert (info.db_id, info.dat_format, info.remote) == ('retroachievements', 'frit-ra-json', True)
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


def test_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Fetching MUST dump every selected console with hash details within the configured limits, reporting a step per console.'''
    calls: list[dict[str, object]] = []
    first, second = Console(id=1, name='One\n'), Console(id=2, name='Two')

    def prepare_dump(client: RetroAchievementsClient, root: Path, /, **kwargs: Any) -> tuple[Path, ...]:
        observer = kwargs.pop('observer')
        calls.append({'root': root, **kwargs})
        if observer is not None:
            observer.consoles(0, 2)
            observer.games(first, 0, None)
            observer.games(first, 1, 2)
            observer.consoles(1, 2, first)
            observer.games(second, 0, 1)
            observer.consoles(2, 2, Console(id=3, name='Unknown'))
        return ()

    monkeypatch.setattr(dbra, 'prepare_dump', prepare_dump)
    steps: list[_Step] = []

    @contextmanager
    def progress(label: str, total: int | None, unit: ProgressUnit) -> Iterator[_Step]:
        assert unit is ProgressUnit.ITEMS
        step = _Step(label)
        steps.append(step)
        try:
            yield step
        finally:
            step.closed = True

    plugin = _plugin(tmp_path, api_key=_KEY, max_outstanding_requests=2, requests_per_second=1.5)
    plugin.fetch(progress, FetchOptions(connection_retries=3))
    plugin.fetch()
    plugin.fetch(options=RetroAchievementsFetchOptions(console_ranges=(range(1, 2),)))
    selected = _plugin(tmp_path, api_key=_KEY, max_outstanding_requests=2, requests_per_second=1.5, consoles=(4, 2))
    selected.fetch()
    selected.fetch(options=RetroAchievementsFetchOptions(console_ranges=(range(1, 2),)))

    expected = {'root': plugin.fetch_path, 'consoles': None, 'hash_details': True, 'rate': 1.5, 'concurrency': 2}
    assert calls == [expected, expected, {**expected, 'consoles': [1]}, {**expected, 'consoles': [2, 4]}, {**expected, 'consoles': [1]}]
    assert [(step.label, step.updates, step.closed) for step in steps] == [
        ('Consoles', [(0, 2), (1, 2), (2, 2)], True),
        ('One ', [(0, None), (1, 2)], True),
        ('Two', [(0, 1)], True),
    ]


def test_populate(tmp_path: Path) -> None:
    '''Fetched snapshots MUST be parsed into a collection.'''
    plugin = _plugin(tmp_path, api_key=_KEY)
    assert plugin.snapshot_path == plugin.fetch_path

    console = Console(id=11, name='Master System')
    game = Game(id=1, title='Game', console_id=11, achievements=2, hashes=(GameHash(md5=_MD5, name='Game.sms'),))
    (plugin.fetch_path / '11').mkdir(parents=True)
    write_snapshot(Snapshot(console=console, created='2026-01-01T00:00:00+00:00', games=(game,)), plugin.fetch_path)

    assert plugin.snapshot_path == plugin.fetch_path
    assert plugin.populate().databases == 1
    collection = plugin.collection
    assert collection is not None
    assert [entry.name for entry in collection[0]] == ['Game']


def test_active_snapshots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Only a successful regular fetch replaces the published console set.'''
    from frit.core.dat.formats.ra_json import RetroAchievementsSnapshot
    from frit.core.dat.retroachievements.lookup import console_database, default_source
    from frit.core.dat.retroachievements.snapshot import ACTIVE_CONSOLES, INDEX, active_consoles
    from frit.core.types.format import InvalidFormat

    fail = False

    def prepare(client: RetroAchievementsClient, root: Path, /, *, consoles: list[int] | None, **kwargs: object) -> tuple[Path, ...]:
        def write(console_id: int) -> Path:
            console = Console(id=console_id, name=f'Console {console_id}')
            game = Game(id=console_id, title=f'Game {console_id}', console_id=console_id, hashes=(GameHash(md5=_MD5),))
            return write_snapshot(Snapshot(console=console, created='2026-01-01T00:00:00+00:00', games=(game,)), root)

        paths = tuple(map(write, (1, 11) if consoles is None else consoles))
        if fail:
            raise RuntimeError('interrupted fetch')
        return paths

    monkeypatch.setattr(dbra, 'prepare_dump', prepare)
    plugin = _plugin(tmp_path, api_key=_KEY)
    plugin.fetch()
    root = plugin.fetch_path
    assert active_consoles(root) == (1, 11)
    assert plugin.populate().databases == 2
    retained = RetroAchievementsSnapshot(root / '1' / INDEX)

    narrowed = _plugin(tmp_path, api_key=_KEY, consoles=(11,))
    fail = True
    with pytest.raises(RuntimeError, match='interrupted fetch'):
        narrowed.fetch()
    assert active_consoles(root) == (1, 11)

    fail = False
    narrowed.fetch()
    assert active_consoles(root) == (11,)
    assert narrowed.needs_update
    assert narrowed.populate().databases == 1
    assert retained[0].name == 'Game 1'
    assert (root / '1' / INDEX).exists()
    assert default_source(root) == 'local'
    assert console_database(1, 'Test', local_db=root, remote=None) is None
    assert console_database(11, 'Test', local_db=root, remote=None) is not None

    narrowed.fetch(options=RetroAchievementsFetchOptions(console_ranges=(range(3, 4),)))
    assert active_consoles(root) == (11,)
    assert (root / '3' / INDEX).exists()
    assert plugin.populate().databases == 1

    (root / ACTIVE_CONSOLES).write_text('[]')
    assert default_source(root) == 'remote'
    assert plugin.needs_update
    assert plugin.populate().databases == 0

    for malformed in (b'broken', b'[true]', b'["../3"]', b'{}'):
        (root / ACTIVE_CONSOLES).write_bytes(malformed)
        with pytest.raises(InvalidFormat, match='Invalid RetroAchievements console selection'):
            active_consoles(root)


@pytest.mark.parametrize(('configured', 'expected'), [(None, [1, 11]), ((11, 9999), [11])])
def test_remote_collection_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, configured: tuple[int, ...] | None, expected: list[int],
) -> None:
    '''Concurrent readers MUST share one successful, filtered catalog, and a failed request MUST be retryable.'''
    plugin = _plugin(tmp_path, api_key=_KEY, consoles=configured)
    calls: list[RetroAchievementsClient] = []

    def consoles(self: RetroAchievementsClient) -> tuple[Console, ...]:
        calls.append(self)
        if len(calls) == 1:
            raise RetroAchievementsError('Catalog unavailable')
        return (Console(id=1, name='Mega Drive'), Console(id=11, name='Master System'), Console(id=9999, name='Other'))

    monkeypatch.setattr(RetroAchievementsClient, 'consoles', consoles)
    with pytest.raises(RetroAchievementsError, match='Catalog unavailable'):
        plugin.remote_collection

    barrier = Barrier(2)

    def read() -> object:
        barrier.wait(timeout=5)
        return plugin.remote_collection

    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = executor.submit(read), executor.submit(read)
        collection = plugin.remote_collection
        assert first.result() is second.result() is collection

    assert collection is not None
    assert [database.console.id for database in collection if isinstance(database, RetroAchievementsLive)] == expected
    assert len(calls) == 2


def test_discover(tmp_path: Path) -> None:
    '''The first discover path holding a console snapshot MUST be used, and none are searched by default.'''
    empty, other, snapshots = tmp_path / 'empty', tmp_path / 'other', tmp_path / 'snapshots'
    (other / 'name').mkdir(parents=True)
    (other / 'name' / 'index.json').write_text('{}')
    (other / '12').mkdir()
    (snapshots / '11').mkdir(parents=True)
    (snapshots / '11' / 'index.json').write_text('{}')
    empty.mkdir()

    assert _plugin(tmp_path).discover_paths == ()
    plugin = _plugin(tmp_path, discover_paths=(tmp_path / 'missing', empty, other, snapshots))
    assert plugin.sources() == (snapshots,)
    assert plugin.snapshot_path == snapshots
