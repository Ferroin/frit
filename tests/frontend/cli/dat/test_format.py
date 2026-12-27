# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for DAT format information commands.'''

from typing import TYPE_CHECKING
lazy import errno
lazy import gzip

import pytest
lazy import yaml

lazy from click.testing import CliRunner

from frit.core.dat.registry import DATABASE_REGISTRY
lazy import frit.frontend.cli.dat.format as format_module

lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.dat.format import detect, format_info
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from pathlib import Path


def test_format_info() -> None:
    '''Format information MUST print metadata for a known DAT format.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'format', 'info', 'logiqx'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output)['id'] == 'logiqx-xml'


@pytest.mark.parametrize('aliases', (False, True))
def test_format_list(aliases: bool) -> None:
    '''Listing MUST print the sorted DAT format IDs, including aliases only when requested.'''
    expected = {*DATABASE_REGISTRY.keys(), *(DATABASE_REGISTRY.aliases.keys() if aliases else ())}
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'format', 'list', '--aliases' if aliases else '--no-aliases'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == sorted(expected)


def test_format_info_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Information requests for unknown formats MUST exit with the invalid-format status.'''
    messages: list[str] = []
    monkeypatch.setattr(format_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    result = CliRunner().invoke(format_info, ('bogus',))
    assert result.exit_code == ExitStatus.INVALID_FORMAT
    assert messages == ['bogus is not a recognized format ID']


@pytest.mark.parametrize('quiet', (False, True))
def test_detect(quiet: bool, dat_file: Path) -> None:
    '''Detection MUST report the detected DAT formats unless quiet.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'format', 'detect', *(('--quiet',) if quiet else ()), str(dat_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == (
        None if quiet else {'logiqx-xml': {'match': 'FULL_MATCH', 'name': DATABASE_REGISTRY['logiqx-xml'].META.name}}
    )


def test_detect_all(dat_file: Path) -> None:
    '''Detection with --all MUST report the detection status of every requested format.'''
    result = CliRunner().invoke(
        CLI,
        ('--output-format', 'yaml', 'dat', 'format', 'detect', '--all', '--format', 'logiqx', '--format', 'clrmamepro', str(dat_file)),
    )
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert set(yaml.safe_load(result.output)) == {'logiqx-xml', 'clrmamepro-txt'}


def test_detect_ignore_extensions(dat_file: Path, tmp_path: Path) -> None:
    '''Detection with --ignore-extensions MUST detect DAT formats by structure regardless of extension.'''
    renamed = tmp_path / 'sample.bin'
    renamed.write_bytes(dat_file.read_bytes())
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'dat', 'format', 'detect', '--ignore-extensions', str(renamed)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == {'logiqx-xml': {'match': 'STRUCTURE_MATCH', 'name': DATABASE_REGISTRY['logiqx-xml'].META.name}}


@pytest.mark.parametrize('quiet', (False, True))
def test_detect_none(quiet: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Detection MUST fail with the autodetection-failed status when no format is detected.'''
    path = tmp_path / 'unknown.bin'
    path.write_bytes(b'not a dat')
    messages: list[str] = []
    monkeypatch.setattr(format_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    result = CliRunner().invoke(detect, (*(('--quiet',) if quiet else ()), str(path)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert result.output == ''
    assert messages == ([] if quiet else [f'No known DAT formats detected for {path}'])


def test_detect_open_failure(dat_file: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''A DAT that cannot be read MUST be logged as an error, and not reported as a usage error.'''
    def fail(self: object, **kwargs: object) -> list[object]:
        raise OSError(errno.EACCES, 'Permission denied', str(dat_file))

    monkeypatch.setattr(DATABASE_REGISTRY.__class__, 'detect_format', fail)
    result = CliRunner().invoke(detect, (str(dat_file),))
    assert result.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert result.output == ''
    assert [(x.levelname, x.message) for x in caplog.records] == [('ERROR', f'Failed to open file {dat_file}: Permission denied')]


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
    config.write_text('version: 1\nexclude-formats:\n  dat: [LOGIQX]\n')
    result = CliRunner().invoke(CLI, ('--config-file', str(config), 'dat', 'format', 'detect', *arguments, str(dat_file)))
    assert result.exit_code == (ExitStatus.AUTODETECTION_FAILED if excluded else ExitStatus.SUCCESS), result.output
