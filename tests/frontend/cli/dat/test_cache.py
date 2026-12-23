# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the `dat cache` command.'''

import json

from typing import TYPE_CHECKING
lazy import os
lazy import time

lazy from zipfile import ZipFile

import pytest
import yaml

lazy from click.testing import CliRunner

lazy from frit.core.dat.diskcache import INDEX_FILE, DiskCache
lazy from frit.core.dat.formats.frit_cache import HEADER
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def test_cache_file_and_skip_and_force(dat_file: Path, cache_home: Path) -> None:
    '''`dat cache` MUST add new entries, skip up-to-date entries, and update on --force or modification.'''
    first = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'cache', str(dat_file)))
    assert first.exit_code == ExitStatus.SUCCESS, first.output
    assert yaml.safe_load(first.stdout) == {
        'added': 1,
        'updated': 0,
        'evicted': 0,
        'broken': 0,
        'missing': 0,
        'errors': [],
    }
    assert DiskCache(cache_home / 'dats').stat().entries == 1

    second = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'cache', str(dat_file)))
    assert second.exit_code == ExitStatus.SUCCESS, second.output
    assert yaml.safe_load(second.stdout) == {
        'added': 0,
        'updated': 0,
        'evicted': 0,
        'broken': 0,
        'missing': 0,
        'errors': [],
    }

    forced = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'cache', '--force', str(dat_file)))
    assert forced.exit_code == ExitStatus.SUCCESS, forced.output
    assert yaml.safe_load(forced.stdout)['updated'] == 1

    os.utime(dat_file, (time.time() + 10, time.time() + 10))
    modified = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'cache', str(dat_file)))
    assert modified.exit_code == ExitStatus.SUCCESS, modified.output
    assert yaml.safe_load(modified.stdout)['updated'] == 1


@pytest.mark.parametrize(('output_format', 'load'), (('yaml', yaml.safe_load), ('json', json.loads), ('json-terse', json.loads)))
def test_cache_structured_output(output_format: str, load: Callable[[str], object], dat_file: Path, cache_home: Path) -> None:
    '''`dat cache` MUST support structured output formats.'''
    result = CliRunner().invoke(CLI, ('--output-format', output_format, 'dat', 'cache', str(dat_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    data = load(result.stdout)
    assert data == {'added': 1, 'updated': 0, 'evicted': 0, 'broken': 0, 'missing': 0, 'errors': []}


@pytest.mark.sandbox_unsafe
def test_cache_directory_and_recursive(dat_file: Path, tmp_path: Path, cache_home: Path) -> None:
    '''`dat cache` MUST respect --recursive and --no-recursive.'''
    dat_dir = tmp_path / 'dats'
    sub_dir = dat_dir / 'sub'
    sub_dir.mkdir(parents=True)
    content = dat_file.read_text(encoding='utf-8')
    (dat_dir / 'top.dat').write_text(content, encoding='utf-8')
    (sub_dir / 'nested.dat').write_text(content, encoding='utf-8')

    non_rec = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'cache', '--no-recursive', str(dat_dir)))
    assert non_rec.exit_code == ExitStatus.SUCCESS, non_rec.output
    assert json.loads(non_rec.stdout)['added'] == 1

    rec = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'cache', '--recursive', str(dat_dir)))
    assert rec.exit_code == ExitStatus.SUCCESS, rec.output
    assert json.loads(rec.stdout)['added'] == 1


def test_cache_eviction_broken_missing(dat_file: Path, tmp_path: Path, cache_home: Path, config_home: Path) -> None:
    '''`dat cache` MUST report evicted, broken, and missing entries separately.'''
    # Which DAT is evicted depends on the order they are stored in, which is only fixed without worker processes.
    (config_home / 'config.yaml').write_text('version: 1\nconcurrency:\n  workers: 0\ncache:\n  dat:\n    disk-entries: 2\n', encoding='utf-8')
    dat_dir = tmp_path / 'dats'
    dat_dir.mkdir()
    content = dat_file.read_text(encoding='utf-8')
    d1 = dat_dir / '1.dat'
    d2 = dat_dir / '2.dat'
    d3 = dat_dir / '3.dat'
    d1.write_text(content, encoding='utf-8')
    d2.write_text(content, encoding='utf-8')
    d3.write_text(content, encoding='utf-8')

    res = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'cache', str(dat_dir)))
    assert res.exit_code == ExitStatus.SUCCESS, res.output
    assert json.loads(res.stdout) == {
        'added': 3,
        'updated': 0,
        'evicted': 1,
        'broken': 0,
        'missing': 0,
        'errors': [],
    }

    # Now remove d2 from disk (missing) and break d3's cache header (broken), then cache d1.
    d2.unlink()
    index = json.loads((cache_home / 'dats' / INDEX_FILE).read_text(encoding='utf-8'))
    d3_dir = next(e['dir'] for e in index['entries'] if e['path'] == str(d3.absolute()))
    (cache_home / 'dats' / d3_dir / HEADER).unlink()

    res2 = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'cache', str(d1)))
    assert res2.exit_code == ExitStatus.SUCCESS, res2.output
    assert json.loads(res2.stdout) == {
        'added': 1,
        'updated': 0,
        'evicted': 0,
        'broken': 1,
        'missing': 1,
        'errors': [],
    }


@pytest.mark.sandbox_unsafe
def test_cache_configured_dats_fallback(dat_file: Path, tmp_path: Path, cache_home: Path, config_home: Path) -> None:
    '''`dat cache` without DATPATH MUST use the configured `dats` path or fail appropriately.'''
    no_cfg = CliRunner().invoke(CLI, ('dat', 'cache'))
    assert no_cfg.exit_code == ExitStatus.BAD_ARGUMENTS

    missing_dir = tmp_path / 'does-not-exist'
    (config_home / 'config.yaml').write_text(f'version: 1\ndats: {missing_dir}\n', encoding='utf-8')
    missing_cfg = CliRunner().invoke(CLI, ('dat', 'cache'))
    assert missing_cfg.exit_code == ExitStatus.BAD_CONFIGURATION

    dats_dir = tmp_path / 'configured-dats'
    dats_dir.mkdir()
    (dats_dir / 'a.dat').write_text(dat_file.read_text(encoding='utf-8'), encoding='utf-8')
    (config_home / 'config.yaml').write_text(f'version: 1\ndats: {dats_dir}\n', encoding='utf-8')

    ok = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'cache'))
    assert ok.exit_code == ExitStatus.SUCCESS, ok.output
    assert json.loads(ok.stdout)['added'] == 1
    explicit = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'cache', '--force', 'default'))
    assert explicit.exit_code == ExitStatus.SUCCESS, explicit.output
    assert json.loads(explicit.stdout)['updated'] == 1


@pytest.mark.parametrize('source', ('db:all', 'db:libretro'))
def test_cache_database_noop(source: str, cache_home: Path, database_manager: object) -> None:
    '''Managed database arguments must leave the DAT disk cache untouched.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'cache', '--force', source))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout) == {'added': 0, 'updated': 0, 'evicted': 0, 'broken': 0, 'missing': 0, 'errors': []}
    assert not (cache_home / 'dats').exists()


def test_cache_unknown_database(database_manager: object) -> None:
    '''The no-op must still reject an unknown database ID.'''
    result = CliRunner().invoke(CLI, ('dat', 'cache', 'db:missing'))
    assert result.exit_code == ExitStatus.BAD_DAT
    assert "Unknown database 'missing'" in result.stderr


def test_cache_errors_and_strict(tmp_path: Path, cache_home: Path, config_home: Path) -> None:
    '''`dat cache` MUST report load errors unless --strict is given, and fail if caching is disabled.'''
    bad = tmp_path / 'bad.dat'
    bad.write_text('<?xml version="1.0"?>\n<datafile><broken', encoding='utf-8')

    non_strict = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'cache', str(bad)))
    assert non_strict.exit_code == ExitStatus.SUCCESS, non_strict.output
    data = json.loads(non_strict.stdout)
    assert data['added'] == 0
    assert len(data['errors']) == 1
    assert data['errors'][0]['path'] == str(bad)

    strict = CliRunner().invoke(CLI, ('dat', 'cache', '--strict', str(bad)))
    assert strict.exit_code == ExitStatus.BAD_DAT

    (config_home / 'config.yaml').write_text('version: 1\ncache:\n  dat:\n    disk-entries: 0\n', encoding='utf-8')
    zero = CliRunner().invoke(CLI, ('dat', 'cache', str(tmp_path)))
    assert zero.exit_code == ExitStatus.BAD_DAT


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)))
def test_cache_worker_pool(workers: int, dat_file: Path, tmp_path: Path, cache_home: Path, config_home: Path) -> None:
    '''Directories of DATs MUST be cached with `concurrency.workers` worker processes, with the same result.'''
    dat_dir = tmp_path / 'dats'
    dat_dir.mkdir()
    content = dat_file.read_text(encoding='utf-8')

    for name in ('a', 'b', 'c'):
        (dat_dir / f'{name}.dat').write_text(content.replace('Test System', f'System {name}'), encoding='utf-8')

    (dat_dir / 'broken.dat').write_text('<?xml version="1.0"?>\n<datafile><broken', encoding='utf-8')
    (config_home / 'config.yaml').write_text(f'version: 1\nconcurrency:\n  workers: {workers}\n')
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'cache', str(dat_dir)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    output = json.loads(result.stdout)
    assert (output['added'], output['updated']) == (3, 0)
    assert [os.path.basename(error['path']) for error in output['errors']] == ['broken.dat']
    assert DiskCache(cache_home / 'dats').stat().entries == 3


def test_cache_archive_directory(dat_file: Path, tmp_path: Path, cache_home: Path) -> None:
    '''An archive directory MUST scope DAT discovery and honor the recursion flag.'''
    archive = tmp_path / 'dats.zip'
    with ZipFile(archive, 'w') as output:
        for member in ('outside.dat', 'selected/top.dat', 'selected/sub/nested.dat'):
            output.write(dat_file, member)

    runner = CliRunner()
    for flag in ('--no-recursive', '--recursive'):
        result = runner.invoke(CLI, ('--output-format', 'json', 'dat', 'cache', flag, f'{archive}#selected'))
        assert result.exit_code == ExitStatus.SUCCESS, result.output
        assert json.loads(result.stdout)['added'] == 1

    assert DiskCache(cache_home / 'dats').stat().entries == 2
