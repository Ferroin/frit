# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for RetroAchievements commands.'''

from typing import TYPE_CHECKING, cast
lazy import importlib
lazy import json

import pytest

lazy from click.testing import CliRunner

lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.dat.retroachievements.api import Console, Game, GameHash
lazy from frit.dat.retroachievements.snapshot import Snapshot, write_snapshot
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.rom.info import info

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.dat.retroachievements.api import DownloadObserver
    from frit.dat.retroachievements.snapshot import DumpProgressObserver


@pytest.fixture
def ra_config(tmp_path: Path) -> Path:
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'version': 0, 'retroachievements': {'local-db': 'db'}}))
    return config


def test_hash_and_options(get_test_data: Callable[[str], Path]) -> None:
    '''ra hash MUST print the RetroAchievements hash of the ROM.'''
    path = get_test_data('synthetic.sms')
    expected = SMSModern(path, autopatch=False).hashes['retroachievements_hash']
    runner = CliRunner()
    for output in ('human', 'yaml', 'json', 'json-terse'):
        result = runner.invoke(CLI, ('--output-format', output, 'ra', 'hash', '--no-autopatch', str(path)))
        assert result.exit_code == 0, result.output
        if output == 'human':
            assert result.stdout == f'{expected}\n'
    module = importlib.import_module('frit.frontend.cli.ra.lookup')
    loading_options = {p.name for p in info.params} - {'skip_hashes', 'hashes'}
    assert loading_options <= {p.name for p in module.lookup.params}


@pytest.mark.parametrize(('output_format', 'interactive'), (('human', True), ('human', False), ('json', True)))
def test_local(
    output_format: str, interactive: bool, ra_config: Path, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Local lookup MUST match without credentials and show status only for human terminal output.'''
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: interactive)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('LINES', '24')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    # Structured output is highlighted on terminals unless NO_COLOR is set, which would make it unparsable.
    monkeypatch.setenv('NO_COLOR', '1')
    path = get_test_data('synthetic.sms')
    rom = SMSModern(path, autopatch=False)
    root = ra_config.parent / 'db'
    root.mkdir()
    game = Game(id=42, title='Synthetic Game', console_id=11, achievements=3, hashes=(GameHash(md5=rom.hashes['retroachievements_hash']),))
    write_snapshot(Snapshot(console=Console(id=11, name='Master System'), created='2026-01-01', games=(game,)), root)
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), '--output-format', output_format, 'ra', 'lookup', '--no-autopatch', str(path)))
    assert result.exit_code == 0, result.output
    if output_format == 'json':
        data = json.loads(result.stdout)
        assert data['matched'] is True
        assert data['matches'][0]['details']['game_id'] == 42
        assert data['errors'] == []
    else:
        assert 'Synthetic Game' in result.stdout

    for stage in ('Loading plugins', 'Hashing ROM', 'Querying RetroAchievements (local)'):
        assert stage not in result.stdout
        assert (stage in result.stderr) is (output_format == 'human' and interactive)
    assert 'Querying RetroAchievements (web)' not in result.stderr


@pytest.mark.parametrize('command', ('lookup', 'offline'))
def test_missing_key(
    command: str, ra_config: Path, get_test_data: Callable[[str], Path], caplog: pytest.LogCaptureFixture,
) -> None:
    '''Remote operations MUST explain where to obtain a missing API key.'''
    args = ('--source', 'remote', str(get_test_data('synthetic.sms'))) if command == 'lookup' else ()
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), 'ra', command, *args))
    assert result.exit_code != 0
    assert 'https://retroachievements.org/settings?tab=applications' in result.output + caplog.text


@pytest.mark.parametrize('explicit', (True, False))
@pytest.mark.parametrize('override', (True, False))
def test_offline(explicit: bool, override: bool, ra_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Offline MUST use the selected key, destination, and configured or overridden request limits.'''
    ra_config.write_text(json.dumps({'version': 0, 'retroachievements': {
        'local-db': 'db', 'api-key': 'configured-key', 'max-outstanding-requests': 2, 'requests-per-second': 8.5,
    }}))
    module = importlib.import_module('frit.frontend.cli.ra.offline')
    keys: list[str] = []
    roots: list[Path] = []

    def client(key: str, *, shared_limit: bool, connection_retries: int) -> object:
        assert not shared_limit
        assert connection_retries == 3
        keys.append(key)
        return object()

    def prepare(
        remote: object, root: Path, *, hash_details: bool, rate: float, concurrency: int, observer: DumpProgressObserver | None,
    ) -> tuple[Path, ...]:
        assert observer is None
        assert hash_details
        assert (rate, concurrency) == ((16.0, 6) if override else (8.5, 2))
        roots.append(root)
        return ()
    monkeypatch.setattr(module, 'client', client)
    monkeypatch.setattr(module, 'prepare_dump', prepare)
    dest = ra_config.parent / 'custom'
    args: tuple[str, ...] = ('--api-key', 'override-key', '--max-outstanding-requests', '6', '--requests-per-second', '16') if override else ()
    args += (str(dest),) if explicit else ()
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), 'ra', 'offline', *args))
    assert result.exit_code == 0, result.output
    assert keys == ['override-key' if override else 'configured-key']
    assert roots == [dest if explicit else ra_config.parent / 'db']
    assert result.stdout == ''


@pytest.mark.parametrize(('output_format', 'interactive', 'visible'), (
    ('human', True, True),
    ('human', False, False),
    ('json', True, False),
    ('json-terse', True, False),
    ('yaml', True, False),
))
def test_offline_progress(
    output_format: str, interactive: bool, visible: bool, ra_config: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Offline MUST show console, game, and download progress at full width only for human output on a terminal.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    module = importlib.import_module('frit.frontend.cli.ra.offline')

    def prepare(*args: object, observer: DumpProgressObserver | None, **kwargs: object) -> tuple[()]:
        assert (observer is not None) is visible
        if observer is not None:
            master_system = Console(id=11, name='Master System')
            game_gear = Console(id=15, name='[bold] Game Gear')
            observer.consoles(0, 2)
            downloads = cast('DownloadObserver', observer)
            listing = downloads.started('API_GetConsoleIDs.php', {'a': '0', 'g': '1'})
            listing.update(0, None)
            listing.update(2048, None)
            listing.finished()
            listing.update(4096, None)
            listing.finished()
            observer.games(master_system, 0, 2)
            games = downloads.started('API_GetGameList.php', {'i': '11', 'h': '1', 'f': '0'})
            games.update(1024, 4096)
            games.finished()
            for endpoint, params in (('API_GetGameList.php', {'i': '99'}), ('API_GetGameList.php', {}),
                                     ('API_GetGameHashes.php', {'i': '5'}), ('API_Other.php', {})):
                downloads.started(endpoint, params).finished()
            observer.games(game_gear, 0, None)
            observer.games(master_system, 1, 2)
            observer.games(master_system, 2, 2)
            observer.consoles(1, 2, master_system)
            observer.games(game_gear, 0, 0)
            observer.consoles(2, 2, game_gear)
        return ()

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: interactive)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('LINES', '24')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    monkeypatch.setattr(module, 'prepare_dump', prepare)
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), '--output-format', output_format, 'ra', 'offline', '--api-key', 'synthetic-key'))
    assert result.exit_code == 0, result.output
    assert ('Loading plugins' in result.stderr) is visible
    if visible:
        frames = tuple(tuple(line.rstrip() for line in chunk.strip().split('\n')) for chunk in unstyle(result.stdout).split('\r') if chunk.strip())
        assert any('Consoles' in frame[0] and frame[0].endswith('0/2') for frame in frames)
        # The bars grow to fill the 100 column terminal, after the trailing padding of the speed column is stripped.
        assert all(len(line) <= 100 and sum(map(line.count, '━╸╺')) >= 40 for frame in frames for line in frame)
        assert any(len(frame) == 2 and 'Downloading console list' in frame[1] and '2.0/? kB' in frame[1] for frame in frames)
        assert any('Downloading game list for Master System' in line and '1.0/4.1 kB' in line for frame in frames for line in frame)
        for label in ('game list for console 99', 'game list for ', 'hashes for game 5', 'API_Other.php'):
            assert any(f'Downloading {label}' in line for frame in frames for line in frame)
        assert any(len(frame) == 3 and 'Master System' in frame[1] and frame[1].endswith('1/2')
                   and '[bold] Game Gear' in frame[2] and frame[2].endswith('0/?') for frame in frames)
        assert any(len(frame) == 2 and frame[0].endswith('1/2') and '[bold] Game Gear' in frame[1]
                   and frame[1].endswith('0/0') for frame in frames)
        assert len(frames[-1]) == 1
        assert 'Consoles' in frames[-1][0] and frames[-1][0].endswith('2/2')
    else:
        assert result.stdout == ''


@pytest.mark.parametrize('override', (True, False))
@pytest.mark.parametrize('output_format', ('human', 'json'))
def test_lookup_key_override(
    override: bool, output_format: str, ra_config: Path, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''CLI lookup MUST pass through the requested source and key and report a web query on a human terminal.'''
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: True)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    # Structured output is highlighted on terminals unless NO_COLOR is set, which would make it unparsable.
    monkeypatch.setenv('NO_COLOR', '1')
    ra_config.write_text(json.dumps({'version': 0, 'retroachievements': {'local-db': 'db', 'api-key': 'config-key'}}))
    module = importlib.import_module('frit.frontend.cli.ra.lookup')
    recorded: list[dict[str, object]] = []

    def lookup(rom: object, *, progress: Callable[[int], None] | None, **kwargs: object) -> tuple[()]:
        recorded.append(kwargs)
        if progress is not None:
            for completed in range(3):
                progress(completed)
        return ()

    monkeypatch.setattr(module, 'lookup_rom', lookup)
    args = ('--api-key', 'override-key') if override else ()
    result = CliRunner().invoke(CLI, (
        '-c', str(ra_config), '--output-format', output_format, 'ra', 'lookup', '--source', 'remote', '--console', '11',
        *args, str(get_test_data('synthetic.sms')),
    ))
    assert result.exit_code == 0, result.output
    if output_format == 'json':
        assert json.loads(result.stdout) == {'matched': False, 'matches': [], 'errors': []}
        assert result.stderr == ''
    else:
        hashing = result.stderr.index('Hashing ROM')
        assert result.stderr.index('Querying RetroAchievements (web)', hashing) > hashing
        assert 'Querying RetroAchievements (local)' not in result.stderr

    assert recorded == [{'source': 'remote', 'local_db': ra_config.parent / 'db', 'connection_retries': 3, 'console': 11,
                         'api_key': 'override-key' if override else 'config-key'}]  # pragma: allowlist secret


def test_offline_failure(ra_config: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''Offline MUST report API and write failures as command errors.'''
    module = importlib.import_module('frit.frontend.cli.ra.offline')

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError('synthetic failure')
    monkeypatch.setattr(module, 'prepare_dump', fail)
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), 'ra', 'offline', '--api-key', 'synthetic-key'))
    assert result.exit_code != 0
    assert 'synthetic failure' in result.output + caplog.text


def test_softpatch(ra_config: Path, get_test_data: Callable[[str], Path]) -> None:
    '''Lookup MUST match the hash after explicit or automatic softpatching.'''
    from io import BytesIO

    from frit.core.file.patch.ips import IPSPatch

    source = get_test_data('synthetic.sms').read_bytes()
    changed = bytes([source[0] ^ 0xFF]) + source[1:]
    base = ra_config.parent / 'base.sms'
    target = ra_config.parent / 'target.sms'
    base.write_bytes(source)
    target.write_bytes(changed)
    patch = base.with_suffix('.ips')
    patch.write_bytes(IPSPatch.generate(BytesIO(source), BytesIO(changed)))
    md5 = SMSModern(target).hashes['retroachievements_hash']
    root = ra_config.parent / 'db'
    root.mkdir()
    game = Game(id=42, title='Patched Game', console_id=11, hashes=(GameHash(md5=md5),))
    write_snapshot(Snapshot(console=Console(id=11, name='Master System'), created='2026-01-01', games=(game,)), root)
    runner = CliRunner()
    args = ('-c', str(ra_config), '--output-format', 'json', 'ra', 'lookup')
    for options, expected in (
        (('--no-autopatch',), False),
        (('--no-autopatch', '--patch', str(patch), '--patch-format', 'ips'), True),
        ((), True),
    ):
        result = runner.invoke(CLI, (*args, *options, str(base)))
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)['matched'] is expected
