# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for patch format information commands.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing', 'errno', 'frit.cli.core', 'frit.cli.patch.format', 'frit.cli.util', 'frit.core.file.patch', 'pytest', 'typing', 'yaml',
)

import errno

from typing import TYPE_CHECKING

import pytest
import yaml

from click.testing import CliRunner

import frit.cli.patch.format as format_module

from frit.cli.core import CLI
from frit.cli.patch.format import FORMAT_CMD, detect, format_info
from frit.cli.util import ExitStatus
from frit.core.file.patch import REGISTRY

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


@pytest.mark.parametrize('fmt, flags', (
    ('ips', {'ips32': {'type': 'bool', 'default': False, 'description': 'Write IPS32 even when classic IPS can address the files.'}}),
    ('xdelta3', {'xdelta3': {'type': 'bool', 'default': False, 'description': 'Write per-window Adler-32 checksums, as xdelta3 does.'}}),
    ('ups', {}),
))
def test_format_info_flags(fmt: str, flags: dict[str, dict[str, object]]) -> None:
    '''Format information MUST list the generation flags each format supports.'''
    result = CliRunner().invoke(format_info, (fmt,))
    assert result.exit_code == 0, result.output
    assert yaml.safe_load(result.output)['generate_flags'] == flags


@pytest.mark.parametrize('aliases', (False, True))
def test_format_list(aliases: bool) -> None:
    '''Listing MUST print the sorted format IDs, including aliases only when requested.'''
    expected = {*REGISTRY.keys(), *(REGISTRY.aliases.keys() if aliases else ())}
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
def test_detect(quiet: bool, ips_file: Path) -> None:
    '''Detection MUST report the detected patch formats unless quiet.'''
    result = CliRunner().invoke(FORMAT_CMD, ('detect', *(('--quiet',) if quiet else ()), str(ips_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == (None if quiet else {'ips': {'match': 'FULL_MATCH', 'name': REGISTRY['ips'].META.name}})


def test_detect_all(ips_file: Path) -> None:
    '''Detection with --all MUST report the detection status of every requested format.'''
    result = CliRunner().invoke(detect, ('--all', '--format', 'ips', '--format', 'ups', str(ips_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert set(yaml.safe_load(result.output)) == {'ips', 'ups'}


def test_detect_ignore_extensions(ips_file: Path, tmp_path: Path) -> None:
    '''Detection with --ignore-extensions MUST detect patch formats by structure regardless of extension.'''
    renamed = tmp_path / 'patch.dat'
    renamed.write_bytes(ips_file.read_bytes())
    result = CliRunner().invoke(detect, ('--ignore-extensions', str(renamed)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == {'ips': {'match': 'STRUCTURE_MATCH', 'name': REGISTRY['ips'].META.name}}


@pytest.mark.parametrize('quiet', (False, True))
def test_detect_none(quiet: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Detection MUST fail with the autodetection-failed status when no format is detected.'''
    path = tmp_path / 'unknown.bin'
    path.write_bytes(b'not a patch')
    messages: list[str] = []
    monkeypatch.setattr(format_module, 'log_message', lambda log, level, msg: messages.append(msg))
    result = CliRunner().invoke(detect, (*(('--quiet',) if quiet else ()), str(path)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert result.output == ''
    assert messages == ([] if quiet else [f'No known patch formats detected for {path}'])


def test_detect_open_failure(ips_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Detection MUST fail with a usage error when the patch cannot be read.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EACCES, 'Permission denied', str(ips_file))

    monkeypatch.setattr(type(REGISTRY), 'detect_format', fail)
    result = CliRunner().invoke(detect, (str(ips_file),))
    assert result.exit_code == 2
    assert f'{ips_file}: Permission denied' in result.output


def test_detect_exclude_formats(ips_file: Path) -> None:
    '''Formats listed in --exclude-patch-formats MUST NOT be checked during detection.'''
    result = CliRunner().invoke(detect, ('--all', '--exclude-patch-formats', 'ips', str(ips_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert 'ips' not in yaml.safe_load(result.output)


@pytest.mark.parametrize(('arguments', 'excluded'), (
    ((), True),
    (('--exclude-patch-formats', 'NONE'), False),
    (('--exclude-patch-formats', ''), False),
    (('--exclude-patch-formats', 'ups'), False),
))
def test_detect_exclude_formats_config(arguments: tuple[str, ...], excluded: bool, ips_file: Path, tmp_path: Path) -> None:
    '''The `exclude-formats.patch` configuration key MUST be used unless --exclude-patch-formats is given.'''
    config = tmp_path / 'config.yaml'
    config.write_text('version: 0\nexclude-formats:\n  patch: [IPS]\n')
    result = CliRunner().invoke(CLI, ('-c', str(config), 'patch', 'format', 'detect', '--all', *arguments, str(ips_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert ('ips' not in yaml.safe_load(result.output)) == excluded


def test_exclude_formats_config_unknown(tmp_path: Path) -> None:
    '''Unknown format IDs in the `exclude-formats` configuration key MUST be rejected for every command.'''
    config = tmp_path / 'config.yaml'
    config.write_text('version: 0\nexclude-formats:\n  container: [bogus]\n')
    result = CliRunner().invoke(CLI, ('-c', str(config), 'version'))
    assert result.exit_code == 2
    assert 'Unknown container format IDs: bogus' in result.output
