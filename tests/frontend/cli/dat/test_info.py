# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the DAT information command.'''

import json

from typing import TYPE_CHECKING
lazy import gzip

import pytest
import yaml

lazy from click.testing import CliRunner

lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.dat.info import info
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@pytest.mark.parametrize('fmt', ((), ('--format', 'logiqx')))
def test_info(fmt: tuple[str, ...], dat_file: Path) -> None:
    '''The info command MUST print the YAML information for the DAT.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'info', *fmt, str(dat_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == LogiqxDAT(dat_file).serializable_info


@pytest.mark.parametrize(('output_format', 'load'), (('yaml', yaml.safe_load), ('json', json.loads), ('json-terse', json.loads)))
def test_info_structured_output(output_format: str, load: Callable[[str], object], dat_file: Path) -> None:
    '''The info command MUST support structured output formats.'''
    result = CliRunner().invoke(CLI, ('--output-format', output_format, 'dat', 'info', str(dat_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    data = load(result.stdout)
    assert isinstance(data, dict)
    assert data['name'] == 'Test System'
    assert data['entries'] == 1


def test_info_exclude_formats(dat_file: Path) -> None:
    '''The info command MUST NOT detect DATs as a format listed in --exclude-dat-formats.'''
    result = CliRunner().invoke(info, ('--exclude-dat-formats', 'logiqx', str(dat_file)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED


def test_info_exclude_container_formats(dat_file: Path, tmp_path: Path) -> None:
    '''The info command MUST respect --exclude-container-formats when loading compressed DATs.'''
    gz_dat = tmp_path / 'test.dat.gz'
    with gzip.open(gz_dat, 'wb') as f:
        f.write(dat_file.read_bytes())

    result = CliRunner().invoke(info, (str(gz_dat),))
    assert result.exit_code == ExitStatus.SUCCESS, result.output

    excluded = CliRunner().invoke(info, ('--exclude-container-formats', 'gzip', str(gz_dat)))
    assert excluded.exit_code == ExitStatus.AUTODETECTION_FAILED


def test_info_uses_disk_cache(dat_file: Path, cache_home: Path) -> None:
    '''The info command MUST cache the DAT on first use and use the cache afterwards, reporting the source of the cache.'''
    first = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'info', str(dat_file)))
    second = CliRunner().invoke(CLI, ('--output-format', 'json', 'dat', 'info', str(dat_file)))

    assert first.exit_code == second.exit_code == ExitStatus.SUCCESS
    assert json.loads(first.stdout)['format'] == 'Logiqx XML DAT file'
    cached = json.loads(second.stdout)
    assert cached['format'] == 'frit DAT cache'
    assert cached['source'] == {'path': str(dat_file.absolute()), 'format': 'logiqx-xml'}
    assert cached['metadata'] == json.loads(first.stdout)['metadata']
    assert cached['entries'] == json.loads(first.stdout)['entries']


def test_info_cache_mark_failure(dat_file: Path, cache_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Failures to record the use of the DAT cache MUST NOT cause the info command to fail.'''
    from frit.core.dat.diskcache import DiskCache, _Index
    from frit.core.dat.formats.logiqx import LogiqxDAT

    calls: list[None] = []

    def broken(*args: object) -> None:
        calls.append(None)
        raise OSError('boom')

    # Loading the DAT with the command would already mark it.
    DiskCache(cache_home / 'dat-v1').store(LogiqxDAT(dat_file))
    monkeypatch.setattr(_Index, 'mark', broken)
    result = CliRunner().invoke(CLI, ('dat', 'info', str(dat_file)))
    assert len(calls) == 1

    assert result.exit_code == ExitStatus.SUCCESS, result.output
