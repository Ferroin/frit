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
lazy from frit.core.filelock import FileLock
lazy from frit.core.rom.cache import ROMDiskCache
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_DAT: str = (
    '<?xml version="1.0"?>\n<datafile>\n  <header><name>{name}</name></header>\n'
    '  <game name="Game"><rom name="game.bin" size="1" crc="00000000"/></game>\n</datafile>\n'
)


def _empty(path: Path, output: str) -> dict[str, object]:
    '''Return what is reported about an empty ROM cache. Its limit depends on the filesystem.'''
    limit = yaml.safe_load(output)['rom']['max-size']
    assert 256 << 20 <= limit <= 1 << 30
    return {
        'path': str(path / 'rom'), 'entries': 0, 'selection': 0, 'content': 0, 'metadata': 0, 'size': 0, 'file-size': 0, 'max-size': limit,
    }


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
        'dat': {'path': str(cache_home / 'dat-v1'), 'entries': 0, 'size': 0},
        'rom': _empty(cache_home, result.stdout),
    }
    assert not (cache_home / 'dat-v1').exists()
    assert not (cache_home / 'rom').exists()


def test_stat(cache_home: Path, tmp_path: Path) -> None:
    '''`cache stat` MUST report the number of entries and total apparent size of the DAT cache.'''
    _fill(tmp_path)
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'cache', 'stat'))
    expected = DiskCache(cache_home / 'dat-v1').stat()

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.stdout) == {
        'dat': {'path': str(cache_home / 'dat-v1'), 'entries': 3, 'size': expected.size},
        'rom': _empty(cache_home, result.stdout),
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
    before = DiskCache(cache_home / 'dat-v1').stat().size
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'cache', 'prune'))
    after = DiskCache(cache_home / 'dat-v1').stat()

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    output = json.loads(result.stdout)
    assert output['removed'] == 1
    assert 0 < output['freed'] <= before - after.size
    assert after.entries == 1


def test_configured_path(tmp_path: Path, config_home: Path) -> None:
    '''The DAT cache MUST be the `dat-v1` subdirectory of the configured cache path, resolved against the configuration file.'''
    (config_home / 'config.yaml').write_text('version: 1\ncache:\n  path: my-cache\n')
    _fill(tmp_path)
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'cache', 'stat'))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout)['dat'] == {
        'path': str(config_home / 'my-cache' / 'dat-v1'),
        'entries': 3,
        'size': DiskCache(config_home / 'my-cache' / 'dat-v1').stat().size,
    }
    assert json.loads(result.stdout)['rom'] == _empty(config_home / 'my-cache', result.stdout)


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


def test_prune_old_dat_cache(cache_home: Path) -> None:
    '''`cache prune` MUST delete the DAT cache of older versions unless it is in use, and report this.'''
    old = cache_home / 'dats'
    old.mkdir()
    (old / 'index.json').write_bytes(bytes(100))

    def prune() -> dict[str, object]:
        result = CliRunner().invoke(CLI, ('--output-format', 'json', 'cache', 'prune'))
        assert result.exit_code == ExitStatus.SUCCESS, result.output
        output: dict[str, object] = json.loads(result.stdout)
        assert output['removed'] == 0
        return output

    with FileLock(old / 'index.lock'):
        assert prune()['dat'] == {'removed': 0, 'freed': 0, 'old-directory': False}

    output = prune()
    assert output['dat'] == {'removed': 0, 'freed': 100, 'old-directory': True}
    assert output['freed'] == 100
    assert not (old / 'index.json').exists()
    assert prune()['dat'] == {'removed': 0, 'freed': 0, 'old-directory': None}


@pytest.mark.parametrize(('command', 'method', 'message'), (
    ('stat', 'stat', 'Failed to read the ROM cache'),
    ('prune', 'prune', 'Failed to prune the ROM cache'),
))
def test_rom_cache_errors(monkeypatch: pytest.MonkeyPatch, command: str, method: str, message: str) -> None:
    def broken(self: ROMDiskCache, **options: object) -> None:
        raise OperationalError('database unavailable')

    monkeypatch.setattr(ROMDiskCache, method, broken)
    result = CliRunner().invoke(CLI, ('cache', command))
    assert result.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert message in result.output


@pytest.mark.parametrize(('command', 'message'), (('stat', 'Failed to read the DAT cache'), ('prune', 'Failed to prune the DAT cache')))
def test_dat_cache_errors(monkeypatch: pytest.MonkeyPatch, command: str, message: str) -> None:
    def broken(self: DiskCache) -> None:
        raise OSError('index unavailable')

    monkeypatch.setattr(DiskCache, command, broken)
    result = CliRunner().invoke(CLI, ('cache', command))
    assert result.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert message in result.output


def test_prune_rom_cache(cache_home: Path, get_test_data: Callable[[str], Path], tmp_path: Path, config_home: Path) -> None:
    '''`cache prune` MUST remove entries of deleted ROMs and the cache of older versions, and report both.'''
    (config_home / 'config.yaml').write_text('version: 1\ncache: {rom: {min-hash-size: 0}}\n')
    path = tmp_path / 'game.nes'
    path.write_bytes(get_test_data('240pee.nes').read_bytes())
    prefix = ('--output-format', 'json')
    result = CliRunner().invoke(CLI, (*prefix, 'rom', 'info', '--hashes', 'crc32', str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    stats = json.loads(CliRunner().invoke(CLI, (*prefix, 'cache', 'stat')).stdout)['rom']
    assert (stats['entries'], stats['selection'], stats['content'], stats['metadata']) == (3, 1, 1, 1)

    # The entries of a ROM in an empty folder are kept.
    (tmp_path / 'other').touch()
    old = cache_home / 'rom-info' / 'cache.sqlite3'
    old.parent.mkdir()
    old.write_bytes(bytes(100))
    path.unlink()
    for removed, deleted in ((1, True), (0, None)):
        result = CliRunner().invoke(CLI, (*prefix, 'cache', 'prune', '--check'))
        assert result.exit_code == ExitStatus.SUCCESS, result.output
        output = json.loads(result.stdout)
        assert output['removed'] == output['rom']['removed'] == 3 * removed
        assert output['freed'] == output['rom']['freed']
        assert output['dat'] == {'removed': 0, 'freed': 0, 'old-directory': None}
        assert output['rom'] == {
            'removed': 3 * removed, 'freed': output['freed'], 'selection': removed, 'content': removed, 'metadata': removed,
            'compacted': True, 'old-database': deleted,
        }
    assert not old.exists()
