# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for RetroAchievements commands.'''


from typing import TYPE_CHECKING, Final
lazy import importlib
lazy import json

import pytest

lazy from click.testing import CliRunner

from tests.core.dat.retroachievements.helpers import seed_cache
lazy from frit.core.dat.retroachievements.api import Game, GameHash, HTTPReply, RetroAchievementsClient
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.rom.info import info
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


_CONFIGURED_KEY: Final = 'configured-' * 2


def _write_config(path: Path, **options: object) -> None:
    '''Write a configuration using `db` next to it as the local RetroAchievements database, with extra plugin options.'''
    path.write_text(json.dumps({
        'version': 1,
        'state-dir': str(path.parent / 'state'),
        'plugins': {'frit.core.dat.databases': {'retroachievements': options}},
    }))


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
    assert loading_options - {'raw_fallback'} <= {p.name for p in module.lookup.params}



def test_hash_playlist_without_hash(tmp_path: Path) -> None:
    '''ra hash MUST fail with NOT_SUPPORTED when a playlist has no hash, such as when its first entry is missing.'''
    playlist = tmp_path / 'game.m3u'
    playlist.write_text('missing.cue\n', encoding='utf-8')
    result = CliRunner().invoke(CLI, ('ra', 'hash', str(playlist)))
    assert result.exit_code == ExitStatus.NOT_SUPPORTED, result.output
    assert result.stdout == ''
    assert 'No RetroAchievements hash could be computed' in result.stderr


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
    seed_cache(ra_config.parent / 'state' / 'retroachievements' / 'dats', 11, game)
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), '--output-format', output_format, 'ra', 'lookup', '--no-autopatch', str(path)))
    assert result.exit_code == 0, result.output
    if output_format == 'json':
        data = json.loads(result.stdout)
        assert data['matched'] is True
        assert data['matches'][0]['details']['game_id'] == 42
        assert data['errors'] == []
    else:
        assert 'Synthetic Game' in result.stdout

    for stage in ('Loading plugins', 'Hashing ROM', 'Querying RetroAchievements'):
        assert stage not in result.stdout
        assert (stage in result.stderr) is (output_format == 'human' and interactive)


@pytest.mark.parametrize('command', (('ra', 'lookup'), ('db', 'update', 'retroachievements')))
def test_missing_key(
    command: tuple[str, ...], ra_config: Path, get_test_data: Callable[[str], Path], caplog: pytest.LogCaptureFixture,
) -> None:
    '''Remote operations MUST explain where to obtain a missing API key.'''
    args = (str(get_test_data('synthetic.sms')),) if command[0] == 'ra' else ()
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), *command, *args))
    assert result.exit_code != 0
    assert 'https://retroachievements.org/settings?tab=applications' in result.output + caplog.text


@pytest.mark.usefixtures('stub_ra_transport')
def test_update_consoles(ra_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Updating and one-off console selection use the paginated cache API.'''
    _write_config(ra_config, api_key=_CONFIGURED_KEY, consoles=[11])
    selected: list[int] = []

    def request(self: RetroAchievementsClient, endpoint: str, **params: int) -> tuple[HTTPReply, object]:
        assert endpoint == 'API_GetGameList.php'
        selected.append(params['i'])
        return HTTPReply(body=b''), []

    monkeypatch.setattr(RetroAchievementsClient, 'request_cached', request)
    runner = CliRunner()
    command = ('-c', str(ra_config), '--output-format', 'json', 'db', 'update', 'retroachievements')
    result = runner.invoke(CLI, command)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)['databases'] == 1
    result = runner.invoke(CLI, (*command, '--match', '4, 10 - 12', '--match', '2'))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)['databases'] == 5
    assert selected == [11, 2, 4, 10, 11, 12]


@pytest.mark.parametrize('selection', ('', '4,', 'NES', '12-10', '-4', '1-2-3', '1' * 5000))
def test_offline_invalid_consoles(selection: str, ra_config: Path) -> None:
    '''Invalid console selections MUST be rejected as usage errors.'''
    result = CliRunner().invoke(CLI, ('-c', str(ra_config), 'db', 'update', 'retroachievements', '--match', selection))
    assert result.exit_code == 2
    assert 'Invalid value for' in result.output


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
        '-c', str(ra_config), '--output-format', output_format, 'ra', 'lookup', '--console', '11',
        *args, str(get_test_data('synthetic.sms')),
    ))
    assert result.exit_code == 0, result.output
    if output_format == 'json':
        assert json.loads(result.stdout) == {'matched': False, 'matches': [], 'filtered': 0, 'errors': []}
        assert result.stderr == ''
    else:
        hashing = result.stderr.index('Hashing ROM')
        assert result.stderr.index('Querying RetroAchievements', hashing) > hashing

    assert len(recorded) == 1
    assert recorded[0]['console'] == 11
    assert recorded[0]['consoles'] is None


@pytest.mark.usefixtures('stub_ra_transport')
def test_offline_failure(ra_config: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''Offline MUST report API and write failures as command errors.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError('synthetic failure')
    monkeypatch.setattr(RetroAchievementsClient, 'request_cached', fail)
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
    game = Game(id=42, title='Patched Game', console_id=11, hashes=(GameHash(md5=md5),))
    seed_cache(ra_config.parent / 'state' / 'retroachievements' / 'dats', 11, game)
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


def test_lookup_filtered(ra_config: Path, get_test_data: Callable[[str], Path]) -> None:
    '''Only the name filtering options MUST be offered, selecting the games looked up by their titles.'''
    path = get_test_data('synthetic.sms')
    rom = SMSModern(path, autopatch=False)
    game = Game(id=42, title='Synthetic Game', console_id=11, achievements=3, hashes=(GameHash(md5=rom.hashes['retroachievements_hash']),))
    seed_cache(ra_config.parent / 'state' / 'retroachievements' / 'dats', 11, game)
    args = ('-c', str(ra_config), '--output-format', 'json', 'ra', 'lookup', '--no-autopatch')
    runner = CliRunner()

    result = runner.invoke(CLI, (*args, '-x', '/^synthetic/i', str(path)))
    assert result.exit_code == 0, result.output
    assert (json.loads(result.stdout)['matched'], json.loads(result.stdout)['filtered']) == (True, 0)

    result = runner.invoke(CLI, (*args, '-X', 'Synthetic', str(path)))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {'matched': False, 'matches': [], 'filtered': 1, 'errors': []}

    for option in ('--no-bios', '-R', '-L', '--filter-category-regex', '--only-retail'):
        assert runner.invoke(CLI, (*args, option, 'USA', str(path))).exit_code == 2
