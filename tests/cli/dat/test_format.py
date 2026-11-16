# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for DAT format information commands.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'errno',
    'frit.cli.core',
    'frit.cli.dat.format',
    'frit.cli.util',
    'frit.dat.registry',
    'gzip',
    'pytest',
    'typing',
    'yaml',
)

import errno
import gzip

from typing import TYPE_CHECKING

import pytest
import yaml

from click.testing import CliRunner

import frit.cli.dat.format as format_module

from frit.cli.core import CLI
from frit.cli.dat.format import FORMAT_CMD, detect, format_info
from frit.cli.util import ExitStatus
from frit.dat.registry import DATABASE_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def test_format_info() -> None:
    '''Format information MUST print metadata for a known DAT format.'''
    result = CliRunner().invoke(format_info, ('logiqx',))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output)['id'] == 'logiqx-xml'


@pytest.mark.parametrize('aliases', (False, True))
def test_format_list(aliases: bool) -> None:
    '''Listing MUST print the sorted DAT format IDs, including aliases only when requested.'''
    expected = {*DATABASE_REGISTRY.keys(), *(DATABASE_REGISTRY.aliases.keys() if aliases else ())}
    result = CliRunner().invoke(FORMAT_CMD, ('list', '--aliases' if aliases else '--no-aliases'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == sorted(expected)


def test_format_info_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Information requests for unknown formats MUST exit with the invalid-format status.'''
    messages: list[str] = []
    monkeypatch.setattr(format_module, 'log_message', lambda log, level, msg: messages.append(msg))
    result = CliRunner().invoke(format_info, ('bogus',))
    assert result.exit_code == ExitStatus.INVALID_FORMAT
    assert messages == ['bogus is not a recognized format ID']


@pytest.mark.parametrize('quiet', (False, True))
def test_detect(quiet: bool, dat_file: Path) -> None:
    '''Detection MUST report the detected DAT formats unless quiet.'''
    result = CliRunner().invoke(FORMAT_CMD, ('detect', *(('--quiet',) if quiet else ()), str(dat_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == (
        None if quiet else {'logiqx-xml': {'match': 'FULL_MATCH', 'name': DATABASE_REGISTRY['logiqx-xml'].META.name}}
    )


def test_detect_all(dat_file: Path) -> None:
    '''Detection with --all MUST report the detection status of every requested format.'''
    result = CliRunner().invoke(detect, ('--all', '--format', 'logiqx', '--format', 'clrmamepro', str(dat_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert set(yaml.safe_load(result.output)) == {'logiqx-xml', 'clrmamepro-txt'}


def test_detect_ignore_extensions(dat_file: Path, tmp_path: Path) -> None:
    '''Detection with --ignore-extensions MUST detect DAT formats by structure regardless of extension.'''
    renamed = tmp_path / 'sample.bin'
    renamed.write_bytes(dat_file.read_bytes())
    result = CliRunner().invoke(detect, ('--ignore-extensions', str(renamed)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == {'logiqx-xml': {'match': 'STRUCTURE_MATCH', 'name': DATABASE_REGISTRY['logiqx-xml'].META.name}}


@pytest.mark.parametrize('quiet', (False, True))
def test_detect_none(quiet: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Detection MUST fail with the autodetection-failed status when no format is detected.'''
    path = tmp_path / 'unknown.bin'
    path.write_bytes(b'not a dat')
    messages: list[str] = []
    monkeypatch.setattr(format_module, 'log_message', lambda log, level, msg: messages.append(msg))
    result = CliRunner().invoke(detect, (*(('--quiet',) if quiet else ()), str(path)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert result.output == ''
    assert messages == ([] if quiet else [f'No known DAT formats detected for {path}'])


def test_detect_open_failure(dat_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Detection MUST fail cleanly when reading the DAT file raises an OSError.'''
    def fail(self: object, **kwargs: object) -> list[object]:
        raise OSError(errno.EACCES, 'Permission denied', str(dat_file))

    monkeypatch.setattr(DATABASE_REGISTRY.__class__, 'detect_format', fail)
    result = CliRunner().invoke(detect, (str(dat_file),))
    assert result.exit_code != ExitStatus.SUCCESS
    assert f'{dat_file}: Permission denied' in result.output


def test_detect_exclude_formats(dat_file: Path) -> None:
    '''Detection MUST NOT report formats excluded with --exclude-dat-formats.'''
    result = CliRunner().invoke(detect, ('--exclude-dat-formats', 'logiqx', str(dat_file)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED


def test_detect_exclude_container_formats(dat_file: Path, tmp_path: Path) -> None:
    '''Detection MUST respect --exclude-container-formats when inspecting compressed DATs.'''
    gz_dat = tmp_path / 'test.dat.gz'
    with gzip.open(gz_dat, 'wb') as f:
        f.write(dat_file.read_bytes())

    result = CliRunner().invoke(detect, (str(gz_dat),))
    assert result.exit_code == ExitStatus.SUCCESS, result.output

    excluded = CliRunner().invoke(detect, ('--exclude-container-formats', 'gzip', str(gz_dat)))
    assert excluded.exit_code == ExitStatus.AUTODETECTION_FAILED


@pytest.mark.parametrize(('arguments', 'excluded'), (
    ((), True),
    (('--exclude-dat-formats', 'none'), False),
))
def test_detect_exclude_formats_config(arguments: tuple[str, ...], excluded: bool, dat_file: Path, tmp_path: Path) -> None:
    '''The `exclude-formats.dat` configuration key MUST be used unless --exclude-dat-formats is given.'''
    config = tmp_path / 'config.yaml'
    config.write_text('version: 0\nexclude-formats:\n  dat: [LOGIQX]\n')
    result = CliRunner().invoke(CLI, ('--config-file', str(config), 'dat', 'format', 'detect', *arguments, str(dat_file)))
    assert result.exit_code == (ExitStatus.AUTODETECTION_FAILED if excluded else ExitStatus.SUCCESS), result.output
