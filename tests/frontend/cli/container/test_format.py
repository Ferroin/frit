# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.frontend.cli.container.format.'''

import logging

from typing import TYPE_CHECKING
lazy import errno

import pytest
lazy import yaml

lazy from click.testing import CliRunner

lazy import frit.frontend.cli.container.format as format_module

lazy from frit.core.file.container import REGISTRY
lazy from frit.frontend.cli.container.format import detect, format_info
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('aliases', (False, True))
def test_format_list(aliases: bool) -> None:
    '''Listing MUST print the sorted container format IDs, including aliases only when requested.'''
    expected = {*REGISTRY.keys(), *(REGISTRY.aliases.keys() if aliases else ())}
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'container', 'format', 'list', '--aliases' if aliases else '--no-aliases'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == sorted(expected)


def test_format_info() -> None:
    '''Information requests MUST print the format metadata.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'container', 'format', 'info', 'zip'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == REGISTRY['zip'].META.serializable_info


def test_format_info_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Information requests for unknown formats MUST exit with the invalid-format status.'''
    messages: list[str] = []
    monkeypatch.setattr(format_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    result = CliRunner().invoke(format_info, ('bogus',))
    assert result.exit_code == ExitStatus.INVALID_FORMAT
    assert messages == ['bogus is not a recognized container format ID']


@pytest.mark.parametrize('quiet', (False, True))
def test_detect(quiet: bool, zip_file: Path) -> None:
    '''Detection MUST report the detected container formats unless quiet.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'container', 'format', 'detect', *(('--quiet',) if quiet else ()), str(zip_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == (None if quiet else {'zip': {'match': 'FULL_MATCH', 'name': REGISTRY['zip'].META.name}})


def test_detect_all(gzip_file: Path) -> None:
    '''Detection with --all MUST report the detection status of every requested format.'''
    result = CliRunner().invoke(
        CLI,
        ('--output-format', 'yaml', 'container', 'format', 'detect', '--all', '--format', 'gzip', '--format', 'zip', str(gzip_file)),
    )
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == {
        'gzip': {'match': 'FULL_MATCH', 'name': REGISTRY['gzip'].META.name},
        'zip': {'match': 'NO_MATCH', 'name': REGISTRY['zip'].META.name},
    }


@pytest.mark.parametrize('quiet', (False, True))
def test_detect_none(quiet: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Detection MUST fail with the autodetection-failed status when no format is detected.'''
    path = tmp_path / 'unknown.bin'
    path.write_bytes(b'not a container')
    messages: list[str] = []
    monkeypatch.setattr(format_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    result = CliRunner().invoke(detect, (*(('--quiet',) if quiet else ()), str(path)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert result.output == ''
    assert messages == ([] if quiet else [f'No known container formats detected for {path}'])


def test_detect_open_failure(zip_file: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''A container that cannot be read MUST be logged as an error, and not reported as a usage error.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EACCES, 'Permission denied', str(zip_file))

    monkeypatch.setattr(type(REGISTRY), 'detect_format', fail)
    result = CliRunner().invoke(detect, (str(zip_file),))
    assert result.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert result.output == ''
    assert [(x.levelname, x.message) for x in caplog.records] == [('ERROR', f'Failed to open file {zip_file}: Permission denied')]


@pytest.mark.parametrize('excluded', ('zip', 'ZIP'))
def test_detect_exclude_formats(excluded: str, zip_file: Path) -> None:
    '''Formats listed in --exclude-container-formats MUST NOT be checked during detection.'''
    result = CliRunner().invoke(
        CLI,
        ('--output-format', 'yaml', 'container', 'format', 'detect', '--exclude-container-formats', excluded, str(zip_file)),
    )
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED

    result = CliRunner().invoke(
        CLI,
        ('--output-format', 'yaml', 'container', 'format', 'detect', '--all', '--exclude-container-formats', f'{excluded},gz', str(zip_file)),
    )
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert not {'zip', 'gzip'} & set(yaml.safe_load(result.output))


def test_detect_exclude_unknown_format(zip_file: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Unknown IDs in --exclude-container-formats MUST be warned about and ignored.'''
    caplog.set_level(logging.WARNING)
    result = CliRunner().invoke(detect, ('--exclude-container-formats', 'bogus', str(zip_file)))
    assert result.exit_code == 0, result.output
    assert 'Ignoring unknown excluded container format IDs: bogus' in [r.getMessage() for r in caplog.records]


def test_detect_ignore_extensions(zip_file: Path, tmp_path: Path) -> None:
    '''Detection with --ignore-extensions MUST detect container formats by structure regardless of extension.'''
    renamed = tmp_path / 'archive.dat'
    renamed.write_bytes(zip_file.read_bytes())
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'container', 'format', 'detect', '--ignore-extensions', str(renamed)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == {'zip': {'match': 'STRUCTURE_MATCH', 'name': REGISTRY['zip'].META.name}}
