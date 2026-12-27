# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.frontend.cli.rom.format.'''

from typing import TYPE_CHECKING
lazy import errno

import pytest
lazy import yaml

lazy from click.testing import CliRunner

lazy import frit.frontend.cli.rom.format as format_module

lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

lazy from ....helpers import undetectable_archive

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@pytest.mark.parametrize('arguments, shown', (
    ((), True),
    (('--all',), True),
    (('--quiet',), False),
))
def test_detect_undetectable_archive(
    arguments: tuple[str, ...], shown: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Archives with no single file to check MUST fail detection, reporting why unless quiet.'''
    path = undetectable_archive(tmp_path)
    messages: list[str] = []
    monkeypatch.setattr(format_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))

    result = CliRunner().invoke(format_module.detect, (*arguments, str(path)))

    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert ('UNDETECTABLE' in result.output) is shown
    assert messages == ([f'Cannot determine format of {path}: the archive holds more than one file that may be the ROM'] if shown else [])


def test_detect_known_format(get_test_data: Callable[[str], Path]) -> None:
    '''Detection still succeeds for files whose format can be determined.'''
    result = CliRunner().invoke(format_module.detect, (str(get_test_data('240pee.nes')),))

    assert result.exit_code == ExitStatus.SUCCESS
    assert 'nintendo-entertainment-system-nes2.0' in result.output


@pytest.mark.parametrize('aliases', (False, True))
def test_format_list(aliases: bool) -> None:
    '''Listing MUST print the sorted ROM format IDs, including aliases only when requested.'''
    expected = {*FORMAT_REGISTRY.keys(), *(FORMAT_REGISTRY.aliases.keys() if aliases else ())}
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'format', 'list', '--aliases' if aliases else '--no-aliases'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == sorted(expected)


def test_format_info() -> None:
    '''Information requests MUST print the format metadata.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'format', 'info', 'nintendo-entertainment-system-ines'))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == FORMAT_REGISTRY['nintendo-entertainment-system-ines'].META.serializable_info


def test_format_info_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Information requests for unknown formats MUST exit with the invalid-format status.'''
    messages: list[str] = []
    monkeypatch.setattr(format_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    result = CliRunner().invoke(format_module.format_info, ('bogus',))
    assert result.exit_code == ExitStatus.INVALID_FORMAT
    assert messages == ['bogus is not a recognized ROM format ID']


@pytest.mark.parametrize('quiet', (False, True))
def test_detect_none(quiet: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Detection MUST fail with the autodetection-failed status when no format is detected.'''
    path = tmp_path / 'unknown.bin'
    path.write_bytes(b'not a ROM')
    messages: list[str] = []
    monkeypatch.setattr(format_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    result = CliRunner().invoke(format_module.detect, (*(('--quiet',) if quiet else ()), str(path)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert result.output == ''
    assert messages == ([] if quiet else [f'No known ROM formats detected for {path}'])


def test_detect_open_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''A ROM that cannot be read MUST be logged as an error, and not reported as a usage error.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(b'rom')

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EACCES, 'Permission denied', str(path))

    monkeypatch.setattr(type(FORMAT_REGISTRY), 'detect_format', fail)
    result = CliRunner().invoke(format_module.FORMAT_CMD, ('detect', str(path)))
    assert result.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert result.output == ''
    assert [(x.levelname, x.message) for x in caplog.records] == [('ERROR', f'Failed to open file {path}: Permission denied')]


def test_detect_exclude_formats(get_test_data: Callable[[str], Path]) -> None:
    '''Formats listed in --exclude-rom-formats MUST NOT be checked during detection.'''
    nes2 = 'nintendo-entertainment-system-nes2.0'
    path = str(get_test_data('240pee.nes'))
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'format', 'detect', '--all', '--exclude-rom-formats', nes2, path))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    detected = yaml.safe_load(result.output)
    assert nes2 not in detected
    assert 'nintendo-entertainment-system-ines' in detected


def test_detect_ignore_extensions(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Detection with --ignore-extensions MUST detect formats by structure regardless of extension.'''
    renamed = tmp_path / '240pee.dat'
    renamed.write_bytes(get_test_data('240pee.nes').read_bytes())
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'format', 'detect', '--ignore-extensions', str(renamed)))

    assert result.exit_code == ExitStatus.SUCCESS, result.output
    detected = yaml.safe_load(result.output)
    assert detected['nintendo-entertainment-system-nes2.0']['match'] == 'STRUCTURE_MATCH'
