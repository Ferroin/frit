# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for RetroAchievements commands.'''

import re

from typing import TYPE_CHECKING, Final
lazy import importlib
lazy import json

import pytest

lazy from click.testing import CliRunner

lazy from frit.core.dat.databases import retroachievements as dbra
lazy from frit.core.dat.retroachievements.api import Console, Game, GameHash
lazy from frit.core.dat.retroachievements.snapshot import Snapshot, write_snapshot
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.rom.info import info

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.core.dat.retroachievements.snapshot import DumpProgressObserver

# The elapsed and remaining time columns that end every progress bar; the latter is blank when the total is unknown.
_TIMES: Final = re.compile(r' \d+:\d\d:\d\d(?: (?:-:--:--|\d+:\d\d:\d\d))?$')
_CONFIGURED_KEY: Final = 'configured-' * 2


def _write_config(path: Path, **options: object) -> None:
    '''Write a configuration using `db` next to it as the local RetroAchievements database, with extra plugin options.'''
    path.write_text(json.dumps({
        'version': 0,
        'state-dir': str(path.parent / 'state'),
        'plugins': {'frit.core.dat.databases': {'retroachievements': {'discover_paths': [str(path.parent / 'db')], **options}}},
    }))


def _snapshot(root: Path, *games: Game) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    return write_snapshot(Snapshot(console=Console(id=11, name='Master System'), created='2026-01-01', games=games), root)


@pytest.fixture
def ra_config(tmp_path: Path, database_manager: object) -> Path:
    config = tmp_path / 'config.json'
    _write_config(config)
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
    game = Game(id=42, title='Synthetic Game', console_id=11, achievements=3, hashes=(GameHash(md5=rom.hashes['retroachievements_hash']),))
    _snapshot(ra_config.parent / 'db', game)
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


@pytest.mark.parametrize('command', (('ra', 'lookup'), ('db', 'update', 'retroachievements')))
def test_missing_key(
    command: tuple[str, ...], ra_config: Path, get_test_data: Callable[[str], Path], caplog: pytest.LogCaptureFixture,
) -> None:
    '''Remote operations MUST explain where to obtain a missing API key.'''
    args = ('--source', 'remote', str(get_test_data('synthetic.sms'))) if command[0] == 'ra' else ()
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), *command, *args))
    assert result.exit_code != 0
    assert 'https://retroachievements.org/settings?tab=applications' in result.output + caplog.text


def test_offline(ra_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Updating MUST fetch with the configured key and request limits, and parse what it fetched.'''
    _write_config(ra_config, api_key=_CONFIGURED_KEY, max_outstanding_requests=2, requests_per_second=8.5, source_url='https://ra.invalid')
    keys: list[tuple[str, str | None]] = []
    roots: list[Path] = []

    def client(key: str, *, shared_limit: bool, connection_retries: int, base_url: str | None) -> object:
        assert not shared_limit
        assert connection_retries == 3
        keys.append((key, base_url))
        return object()

    def prepare(
        remote: object, root: Path, *, consoles: list[int] | None, hash_details: bool, rate: float, concurrency: int,
        observer: DumpProgressObserver | None,
    ) -> tuple[Path, ...]:
        assert observer is None
        assert consoles is None
        assert hash_details
        assert (rate, concurrency) == (8.5, 2)
        roots.append(root)
        return (_snapshot(root, Game(id=1, title='Game', console_id=11, hashes=(GameHash(md5='0' * 32),))),)

    monkeypatch.setattr(dbra, 'client', client)
    monkeypatch.setattr(dbra, 'prepare_dump', prepare)
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), '--output-format', 'json', 'db', 'update', 'retroachievements'))
    assert result.exit_code == 0, result.output
    assert keys == [(_CONFIGURED_KEY, 'https://ra.invalid')]
    assert roots == [ra_config.parent / 'state' / 'retroachievements' / 'dats']
    assert json.loads(result.stdout) == {'database': 'retroachievements', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': []}


def test_offline_consoles(ra_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''--match MUST select the consoles that are fetched.'''
    _write_config(ra_config, api_key=_CONFIGURED_KEY, consoles=[11])
    selected: list[list[int] | None] = []

    from frit.core.dat.retroachievements.snapshot import active_consoles

    def prepare(remote: object, root: Path, /, *, consoles: list[int] | None, **kwargs: object) -> tuple[Path, ...]:
        selected.append(consoles)
        return (_snapshot(root, Game(id=1, title='Game', console_id=11, hashes=(GameHash(md5='0' * 32),))),)

    monkeypatch.setattr(dbra, 'prepare_dump', prepare)
    runner = CliRunner()
    command = ('-c', str(ra_config), 'db', 'update', 'retroachievements')
    result = runner.invoke(CLI, command)
    assert result.exit_code == 0, result.output
    result = runner.invoke(CLI, (*command, '--match', '4, 10 - 12', '--match', '2'))
    assert result.exit_code == 0, result.output
    assert selected == [[11], [2, 4, 10, 11, 12]]
    assert active_consoles(ra_config.parent / 'state' / 'retroachievements' / 'dats') == (11,)


@pytest.mark.parametrize('selection', ('', '4,', 'NES', '12-10', '-4', '1-2-3', '1' * 5000))
def test_offline_invalid_consoles(selection: str, ra_config: Path) -> None:
    '''Invalid console selections MUST be rejected as usage errors.'''
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), 'db', 'update', 'retroachievements', '--match', selection))
    assert result.exit_code == 2
    assert 'Invalid value for' in result.output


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
    '''Updating MUST show progress levels on separate, full-width rows for human output on a terminal.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    def prepare(remote: object, root: Path, /, *, observer: DumpProgressObserver | None, **kwargs: object) -> tuple[Path, ...]:
        snapshot = _snapshot(root, Game(id=1, title='Game', console_id=11, hashes=(GameHash(md5='0' * 32),)))
        assert (observer is not None) is visible
        if observer is not None:
            master_system = Console(id=11, name='Master System')
            game_gear = Console(id=15, name='[bold] Game Gear')
            observer.consoles(0, 2)
            observer.games(master_system, 0, 2)
            observer.games(game_gear, 0, None)
            observer.games(master_system, 1, 2)
            observer.games(master_system, 2, 2)
            observer.consoles(1, 2, master_system)
            observer.games(game_gear, 0, 0)
            observer.consoles(2, 2, game_gear)
        return (snapshot,)

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: interactive)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('LINES', '24')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    # The bar widths asserted below change when NO_COLOR in the caller's environment disables color.
    monkeypatch.delenv('NO_COLOR', raising=False)
    monkeypatch.setattr(dbra, 'prepare_dump', prepare)
    _write_config(ra_config, api_key=_CONFIGURED_KEY)
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), '--output-format', output_format, 'db', 'update', 'retroachievements'))
    assert result.exit_code == 0, result.output
    assert ('Loading plugins' in result.stderr) is visible
    if visible:
        # The summary printed after the progress bars is left out.
        raw = tuple(
            tuple(line.rstrip() for line in chunk.strip().split('\n') if any(map(line.__contains__, '━╸╺')))
            for chunk in unstyle(result.stdout).split('\r') if any(map(chunk.__contains__, '━╸╺'))
        )
        # Every bar ends with its elapsed and remaining time, which are dropped before checking the counters.
        assert all(_TIMES.search(line) for frame in raw for line in frame)
        frames = tuple(tuple(_TIMES.sub('', line) for line in frame) for frame in raw)
        # The bars grow to fill the 100 column terminal.
        assert all(len(line) <= 100 and sum(map(line.count, '━╸╺')) >= 40 for frame in frames for line in frame)
        assert any('Consoles' in frame[0] and frame[0].endswith('0/2') for frame in frames)
        assert any(len(frame) == 3 and 'Master System' in frame[1] and frame[1].endswith('1/2')
                   and '[bold] Game Gear' in frame[2] and frame[2].endswith('0/?') for frame in frames)
        assert any(len(frame) == 2 and frame[0].endswith('1/2') and '[bold] Game Gear' in frame[1]
                   and frame[1].endswith('0/0') for frame in frames)
        assert any(len(frame) == 1 and 'Consoles' in frame[0] and frame[0].endswith('2/2') for frame in frames)
        assert any(len(frame) == 1 and 'Parsing database files' in frame[0] and frame[0].endswith('1/1') for frame in frames)
    else:
        assert 'Consoles' not in result.stdout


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
    _write_config(ra_config, api_key=_CONFIGURED_KEY)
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

    assert recorded == [{'source': 'remote', 'local_db': ra_config.parent / 'state' / 'retroachievements' / 'dats', 'connection_retries': 3,
                         'console': 11, 'base_url': None, 'api_key': 'override-key' if override else _CONFIGURED_KEY}]  # pragma: allowlist secret


def test_offline_failure(ra_config: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''Offline MUST report API and write failures as command errors.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError('synthetic failure')
    monkeypatch.setattr(dbra, 'prepare_dump', fail)
    _write_config(ra_config, api_key=_CONFIGURED_KEY)
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), 'db', 'update', 'retroachievements'))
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
    _snapshot(ra_config.parent / 'db', Game(id=42, title='Patched Game', console_id=11, hashes=(GameHash(md5=md5),)))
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
