# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the RetroAchievements report command.'''

from typing import TYPE_CHECKING, cast
lazy import csv
lazy import hashlib
lazy import json
lazy import os

lazy from shutil import copyfile
lazy from zipfile import ZipFile

import pytest
import yaml

lazy from click.testing import CliRunner

from tests.core.dat.retroachievements.helpers import seed_cache
lazy from frit.core.dat.retroachievements.api import Game, GameHash, HTTPReply, RetroAchievementsClient
lazy from frit.frontend.cli.core import CLI
lazy from tests.frontend.cli.helpers import log_messages
lazy from tests.frontend.report_library import make_report_library

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _config(tmp_path: Path) -> dict[str, object]:
    '''Return a configuration using `db` in `tmp_path` as the local RetroAchievements database.'''
    return {
        'version': 1,
        'state-dir': str(tmp_path / 'state'),
    }


@pytest.fixture(autouse=True)
def _databases(database_manager: object) -> None:
    '''Configure the database plugins for each test separately.'''


@pytest.mark.parametrize(('report_format', 'workers', 'output_format', 'interactive'), (
    ('csv', 0, 'human', True),
    pytest.param('json', 2, 'human', True, marks=pytest.mark.sandbox_unsafe),
    ('csv', 0, 'human', False),
    pytest.param('json', 2, 'json', True, marks=pytest.mark.sandbox_unsafe),
))
def test_local(
    report_format: str, workers: int, output_format: str, interactive: bool, tmp_path: Path,
    get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A report MUST list the expected rows in order and show progress only for human terminal output.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: interactive)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('LINES', '24')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    # Structured output is highlighted on terminals unless NO_COLOR is set, which would make it unparsable.
    monkeypatch.setenv('NO_COLOR', '1')
    monkeypatch.chdir(tmp_path)
    roms = tmp_path / 'roms'
    (roms / 'nested').mkdir(parents=True)
    source = get_test_data('synthetic.sms').read_bytes()
    games = []
    hashes = []
    for index, name in enumerate(('content.sms', 'empty.sms', 'patched.sms', 'unknown.sms')):
        data = bytes([source[0] ^ index]) + source[1:]
        md5 = hashlib.md5(data, usedforsecurity=False).hexdigest()
        hashes.append(md5)
        if index == 0:
            with ZipFile(roms / 'archive.zip', 'w') as archive:
                archive.writestr(name, data)
        else:
            (roms / 'nested' / name).write_bytes(data)
        if index < 3:
            games.append(Game(
                id=index + 1, title=name, console_id=11, achievements=0 if index == 1 else 5,
                hashes=(GameHash(md5=md5, patch_url='https://example.invalid/fix' if index == 2 else None),),
            ))

    (roms / 'pico.p8').write_bytes(b'pico-8 cartridge // http://www.pico-8.com\nversion 41\n__lua__\nprint(1)\n')
    (roms / 'readme.txt').write_text('not a ROM', encoding='utf-8')
    seed_cache(tmp_path / 'state' / 'retroachievements' / 'dats', 11, *games)
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({**_config(tmp_path), 'concurrency': {'workers': workers}}))
    output = tmp_path / f'frit-ra-report.{report_format}'
    args = ('-c', str(config), '--output-format', output_format, 'ra', 'report', '--report-format', report_format, str(roms))
    result = CliRunner().invoke(CLI, args)

    assert result.exit_code == 0, result.output
    if output_format == 'json':
        assert json.loads(result.stdout) == {'reported': 5, 'matched': 3, 'filtered': 0, 'ignored': 1, 'errors': 0}

    assert 'Querying RetroAchievements database' not in result.stdout
    frames = unstyle(result.stderr).splitlines()
    scan_frames = [i for i, line in enumerate(frames) if 'Scanning paths and hashing ROMs' in line]
    query_frames = [i for i, line in enumerate(frames) if 'Querying RetroAchievements database' in line]
    if output_format == 'human' and interactive:
        assert '9/9' in frames[scan_frames[-1]]
        assert '0/5' in frames[query_frames[0]]
        assert '5/5' in frames[query_frames[-1]]
        assert scan_frames[-1] < query_frames[0]
    else:
        assert not scan_frames
        assert not query_frames

    header = ['path', 'retroachievements_hash', 'status', 'game_id', 'patch_required']
    expected: list[list[str | int | bool | None]] = [
        [os.path.join('archive.zip', 'content.sms'), hashes[0], 'supported', 1, False],
        [os.path.join('nested', 'empty.sms'), hashes[1], 'no-content', 2, False],
        [os.path.join('nested', 'patched.sms'), hashes[2], 'unsupported', 3, True],
        [os.path.join('nested', 'unknown.sms'), hashes[3], 'unverified', None, None],
        ['pico.p8', None, 'unverified', None, None],
    ]
    if report_format == 'csv':
        with output.open(encoding='utf-8', newline='') as stream:
            rows = list(csv.reader(stream))
        assert rows == [header, *[['' if value is None else str(value) for value in row] for row in expected]]
    else:
        report_rows = cast('list[dict[str, object]]', json.loads(output.read_text(encoding='utf-8')))
        assert all(list(row) == header for row in report_rows)
        assert [list(row.values()) for row in report_rows] == expected

    duplicate = CliRunner().invoke(CLI, args)
    assert 'Output already exists' in duplicate.output
    assert duplicate.exit_code != 0


@pytest.mark.sandbox_unsafe
def test_missing_key(tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    '''A cold cache without credentials MUST produce an error without writing the report.'''
    config = tmp_path / 'config.json'
    config.write_text(json.dumps(_config(tmp_path)))
    copyfile(get_test_data('synthetic.sms'), tmp_path / 'game.sms')
    output = tmp_path / 'report.csv'
    result = CliRunner(env={'COLUMNS': '240'}).invoke(CLI, ('-c', str(config), 'ra', 'report', str(tmp_path), str(output)))
    assert result.exit_code != 0
    assert 'API key is required' in result.output
    assert not output.exists()


@pytest.mark.sandbox_unsafe
@pytest.mark.usefixtures('stub_ra_transport')
def test_remote(tmp_path: Path, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''A live report MUST reuse game lists and hash details across ROMs for the same console.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    source = get_test_data('synthetic.sms')
    md5 = hashlib.md5(source.read_bytes(), usedforsecurity=False).hexdigest()
    for name in ('game.sms', 'other.sms'):
        copyfile(source, roms / name)

    requests: list[tuple[str, int]] = []

    def request(self: RetroAchievementsClient, endpoint: str, **params: int) -> tuple[HTTPReply, object]:
        requests.append((endpoint, params['i']))
        response: object = (
            [{'ID': 42, 'Title': 'Game', 'NumAchievements': 5, 'Hashes': [md5]}]
            if endpoint == 'API_GetGameList.php' else {'Results': [{'MD5': md5, 'PatchUrl': 'https://example.invalid/fix'}]}
        )
        return HTTPReply(body=b''), response

    config = tmp_path / 'config.json'
    config.write_text(json.dumps(_config(tmp_path)))
    monkeypatch.setattr(RetroAchievementsClient, 'request_cached', request)
    output = tmp_path / 'report.yaml'
    result = CliRunner().invoke(CLI, (
        '-c', str(config), 'ra', 'report', '--api-key', 'cli-key', '--report-format', 'yaml', str(roms), str(output),
    ))

    assert result.exit_code == 0, result.output
    assert requests == [('API_GetGameList.php', 11), ('API_GetGameHashes.php', 42)]
    assert yaml.safe_load(output.read_text(encoding='utf-8')) == [
        {'path': name, 'retroachievements_hash': md5, 'status': 'unsupported', 'game_id': 42, 'patch_required': True}
        for name in ('game.sms', 'other.sms')
    ]


def test_describe_without_ra_target_and_rows_filtering(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''_describe MUST return None hash when no RA target exists, and _rows MUST skip filtered or missing consoles.'''
    import re

    from types import SimpleNamespace
    from typing import Any, cast

    from frit.core.types.format import FormatMatch
    from frit.frontend._common.scan import ScanOptions
    from frit.frontend.cli.ra import report as ra_report

    rom_path = tmp_path / 'game.bin'
    rom_path.write_bytes(b'data')
    fake_rom = SimpleNamespace(META=SimpleNamespace(platform='Generic', id='raw'))
    monkeypatch.setattr(ra_report, 'load_rom', lambda *_args, **_kwargs: fake_rom)
    monkeypatch.setattr(ra_report, 'retroachievements_target', lambda _rom: None)
    options = ScanOptions(
        root=tmp_path, autopatch=False, skip_formats=(), skip_patch_formats=(), skip_container_formats=(),
        patch_limits=cast('Any', None),
    )
    assert ra_report._describe(rom_path, FormatMatch.NO_MATCH, (), options, chosen=None) == (
        ('game.bin', 'Generic', 'raw', None),
    )

    monkeypatch.setattr(ra_report, 'console_ids', lambda _platform, format_id=None: (1, 2))
    monkeypatch.setattr(ra_report, 'console_database', lambda _cache, _console, _platform: None)
    rows, matched, filtered = ra_report._rows((('game.bin', 'Generic', 'raw', 'abc123'),), SimpleNamespace(), (2,))  # type: ignore[arg-type]
    assert (matched, filtered) == (0, 0)
    assert rows == [('game.bin', 'abc123', 'unverified', None, None)]

    from frit.core.dat.filter import EntryFilter

    games = {1: 'Kept Game', 2: 'Other Game'}
    monkeypatch.setattr(ra_report, 'console_database', lambda _cache, console, _platform: SimpleNamespace(
        console=SimpleNamespace(id=console),
        match_hash=lambda md5: (SimpleNamespace(
            entry=SimpleNamespace(name=games[console]), support=SimpleNamespace(value='supported'),
            details={'game_id': console, 'patch_required': False},
        ),),
    ))
    entry_filter = EntryFilter(include=(re.compile('Kept'),))
    roms = (('a.bin', 'Generic', 'raw', 'abc123'),)
    rows, matched, filtered = ra_report._rows(roms, cast('Any', SimpleNamespace()), (2,), entry_filter)
    assert (rows, matched, filtered) == ([('a.bin', 'abc123', 'unverified', None, None)], 0, 1)
    rows, matched, filtered = ra_report._rows(roms, cast('Any', SimpleNamespace()), None, entry_filter)
    assert (rows, matched, filtered) == ([('a.bin', 'abc123', 'supported', 1, False)], 1, 0)


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)))
def test_recorded_output(workers: int, tmp_path: Path) -> None:
    '''The full output for the report library MUST be as recorded.'''
    library = make_report_library(tmp_path / 'library')
    library.seed_retroachievements(tmp_path / 'state')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({**_config(tmp_path), 'concurrency': {'workers': workers}}))
    output = tmp_path / 'report.json'
    result = CliRunner().invoke(CLI, (
        '-c', str(config), '--output-format', 'json', 'ra', 'report', '--report-format', 'json', str(library.roms), str(output),
    ))
    assert result.exit_code == 0, result.output
    library.check('cli-ra', {
        'errors': sorted(message for _, message in log_messages(result.stderr)),
        'rows': json.loads(output.read_text(encoding='utf-8')),
        'summary': json.loads(result.stdout),
    }, concurrent=workers > 0)
