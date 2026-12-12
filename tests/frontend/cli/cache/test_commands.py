# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the cache commands.'''

import json

from sqlite3 import OperationalError
from typing import TYPE_CHECKING

import pytest
import yaml

lazy from click.testing import CliRunner

lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.rom.infocache import ROMInfoCache
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from pathlib import Path

_DAT: str = (
    '<?xml version="1.0"?>\n<datafile>\n  <header><name>{name}</name></header>\n'
    '  <game name="Game"><rom name="game.bin" size="1" crc="00000000"/></game>\n</datafile>\n'
)


def _dats(tmp_path: Path, count: int) -> list[Path]:
    paths = []

    for n in range(count):
        path = tmp_path / f'{n}.dat'
        path.write_text(_DAT.format(name=f'DAT {n}'))
        paths.append(path)

    return paths


def _fill(tmp_path: Path, config: Path | None = None) -> list[Path]:
    '''Load three DATs with `dat info`, so that they are cached.'''
    paths = _dats(tmp_path, 3)

    for path in paths:
        result = CliRunner().invoke(CLI, (*(('-c', str(config)) if config else ()), 'dat', 'info', str(path)))
        assert result.exit_code == ExitStatus.SUCCESS, result.output

    return paths


def test_stat_empty(cache_home: Path) -> None:
    '''`cache stat` MUST report an empty DAT cache without creating it.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'cache', 'stat'))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout) == {
        'dat': {'path': str(cache_home / 'dats'), 'entries': 0, 'size': 0},
        'rom-info': {'path': str(cache_home / 'rom-info'), 'entries': 0, 'size': 0},
    }
    assert not (cache_home / 'dats').exists()


def test_stat(cache_home: Path, tmp_path: Path) -> None:
    '''`cache stat` MUST report the number of entries and total apparent size of the DAT cache.'''
    _fill(tmp_path)
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'cache', 'stat'))
    expected = DiskCache(cache_home / 'dats').stat()

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.stdout) == {
        'dat': {'path': str(cache_home / 'dats'), 'entries': 3, 'size': expected.size},
        'rom-info': {'path': str(cache_home / 'rom-info'), 'entries': 0, 'size': 0},
    }
    assert expected.size > 0


def test_prune(cache_home: Path, tmp_path: Path, config_home: Path) -> None:
    '''`cache prune` MUST remove entries for missing DATs and entries over the configured limit, reporting what was removed.'''
    paths = _fill(tmp_path)
    paths[0].unlink()

    nothing = CliRunner().invoke(CLI, ('--output-format', 'json', 'cache', 'prune'))
    assert nothing.exit_code == ExitStatus.SUCCESS, nothing.output
    assert json.loads(nothing.stdout)['removed'] == 1

    config = config_home / 'config.yaml'
    config.write_text('version: 1\ncache:\n  dat:\n    disk-entries: 1\n')
    before = DiskCache(cache_home / 'dats').stat().size
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'cache', 'prune'))
    after = DiskCache(cache_home / 'dats').stat()

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    output = json.loads(result.stdout)
    assert output['removed'] == 1
    assert 0 < output['freed'] <= before - after.size
    assert after.entries == 1


def test_configured_path(tmp_path: Path, config_home: Path) -> None:
    '''The DAT cache MUST be the `dats` subdirectory of the configured cache path, resolved against the configuration file.'''
    (config_home / 'config.yaml').write_text('version: 1\ncache:\n  path: my-cache\n')
    _fill(tmp_path)
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'cache', 'stat'))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout)['dat'] == {
        'path': str(config_home / 'my-cache' / 'dats'),
        'entries': 3,
        'size': DiskCache(config_home / 'my-cache' / 'dats').stat().size,
    }
    assert json.loads(result.stdout)['rom-info'] == {'path': str(config_home / 'my-cache' / 'rom-info'), 'entries': 0, 'size': 0}


def test_errors(cache_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Failures to read the cache MUST be reported with a failing exit status.'''
    def broken(self: DiskCache, *args: object) -> None:
        raise OSError('boom')

    monkeypatch.setattr(DiskCache, 'stat', broken)
    monkeypatch.setattr(DiskCache, 'prune', broken)

    for command in ('stat', 'prune'):
        result = CliRunner().invoke(CLI, ('cache', command))
        assert result.exit_code == ExitStatus.FAILED_TO_OPEN_FILE


def test_group() -> None:
    '''The `cache` group MUST provide the `stat` and `prune` commands.'''
    result = CliRunner().invoke(CLI, ('cache', '--help'))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert 'stat' in result.output and 'prune' in result.output


@pytest.mark.parametrize(('command', 'method', 'message'), (
    ('stat', 'stat', 'Failed to read the ROM info cache'),
    ('prune', 'prune', 'Failed to prune the ROM info cache'),
))
def test_rom_cache_errors(monkeypatch: pytest.MonkeyPatch, command: str, method: str, message: str) -> None:
    def broken(self: ROMInfoCache) -> None:
        raise OperationalError('database unavailable')

    monkeypatch.setattr(ROMInfoCache, method, broken)
    result = CliRunner().invoke(CLI, ('cache', command))
    assert result.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert message in result.output
