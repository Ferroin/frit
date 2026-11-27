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

lazy from frit.core.dat.databases import retroachievements as dbra
lazy from frit.core.dat.retroachievements.api import Console, Game, GameHash
lazy from frit.core.dat.retroachievements.snapshot import Snapshot, write_snapshot
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _config(tmp_path: Path) -> dict[str, object]:
    '''Return a configuration using `db` in `tmp_path` as the local RetroAchievements database.'''
    return {
        'version': 0,
        'state-dir': str(tmp_path / 'state'),
        'plugins': {'frit.core.dat.databases': {'retroachievements': {'discover_paths': [str(tmp_path / 'db')]}}},
    }


@pytest.fixture(autouse=True)
def _databases(database_manager: object) -> None:
    '''Configure the database plugins for each test separately.'''


@pytest.mark.parametrize(('report_format', 'workers', 'output_format', 'interactive'), (
    ('csv', 0, 'human', True),
    ('json', 2, 'human', True),
    ('csv', 0, 'human', False),
    ('json', 2, 'json', True),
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
    root = tmp_path / 'db'
    root.mkdir()
    write_snapshot(Snapshot(console=Console(id=11, name='Master System'), created='2026-01-01', games=tuple(games)), root)
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({**_config(tmp_path), 'concurrency': {'workers': workers}}))
    output = tmp_path / f'frit-ra-report.{report_format}'
    args = ('-c', str(config), '--output-format', output_format, 'ra', 'report', '--report-format', report_format, str(roms))
    result = CliRunner().invoke(CLI, args)

    assert result.exit_code == 0, result.output
    if output_format == 'json':
        assert json.loads(result.stdout) == {'reported': 5, 'matched': 3, 'ignored': 1, 'errors': 0}

    frames = unstyle(result.stdout).splitlines()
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


@pytest.mark.parametrize(
    ('source', 'message'),
    (('local', 'database directory does not exist'), ('remote', 'API key is required')),
)
def test_source_error(source: str, message: str, tmp_path: Path) -> None:
    '''An unavailable database source MUST produce an error without writing the report.'''
    config = tmp_path / 'config.json'
    config.write_text(json.dumps(_config(tmp_path)))
    output = tmp_path / 'report.csv'
    result = CliRunner(env={'COLUMNS': '240'}).invoke(CLI, ('-c', str(config), 'ra', 'report', '--source', source, str(tmp_path), str(output)))

    assert result.exit_code != 0
    assert message in result.output
    assert not output.exists()


def test_remote(tmp_path: Path, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''A live report MUST reuse game lists and hash details across ROMs for the same console.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    source = get_test_data('synthetic.sms')
    md5 = hashlib.md5(source.read_bytes(), usedforsecurity=False).hexdigest()
    for name in ('game.sms', 'other.sms'):
        copyfile(source, roms / name)

    class Remote:
        __slots__ = ()

        def games(self: Remote, console: int, /, *, achievements_only: bool = False) -> tuple[Game, ...]:
            assert console == 11
            assert achievements_only is False
            requests.append(('games', console))
            return (Game(id=42, title='Game', console_id=11, achievements=5, hashes=(GameHash(md5=md5),)),)

        def game_hashes(self: Remote, game: int, /) -> tuple[GameHash, ...]:
            requests.append(('hashes', game))
            return (GameHash(md5=md5, patch_url='https://example.invalid/fix'),)

    requests: list[tuple[str, int]] = []

    def client(key: str, *, shared_limit: bool, connection_retries: int, base_url: str | None) -> Remote:
        assert key == 'cli-key'
        assert shared_limit
        assert connection_retries == 3
        assert base_url is None
        return Remote()

    monkeypatch.setattr(dbra, 'client', client)
    output = tmp_path / 'report.yaml'
    result = CliRunner().invoke(CLI, (
        'ra', 'report', '--source', 'remote', '--api-key', 'cli-key', '--report-format', 'yaml', str(roms), str(output),
    ))

    assert result.exit_code == 0, result.output
    assert requests == [('games', 11), ('hashes', 42)]
    assert yaml.safe_load(output.read_text(encoding='utf-8')) == [
        {'path': name, 'retroachievements_hash': md5, 'status': 'unsupported', 'game_id': 42, 'patch_required': True}
        for name in ('game.sms', 'other.sms')
    ]
