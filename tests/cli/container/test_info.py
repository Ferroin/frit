# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the container information command.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'frit.cli.container.info',
    'frit.cli.core',
    'frit.cli.util',
    'frit.core.file.container.gzip',
    'frit.core.file.container.zip',
    'json',
    'pytest',
    'typing',
    'yaml',
)

import json

from typing import TYPE_CHECKING

import pytest
import yaml

from click.testing import CliRunner

from frit.cli.container.info import info
from frit.cli.core import CLI
from frit.cli.util import ExitStatus
from frit.core.file.container.gzip import GZip
from frit.core.file.container.zip import Zip

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


@pytest.mark.parametrize('fmt', ((), ('--format', 'zip')))
def test_info_zip(fmt: tuple[str, ...], zip_file: Path) -> None:
    '''The info command MUST print the YAML information for the container.'''
    result = CliRunner().invoke(info, (*fmt, str(zip_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == yaml.safe_load(Zip(zip_file).yaml)


@pytest.mark.parametrize('fmt', ((), ('--format', 'gz')))
def test_info_gzip(fmt: tuple[str, ...], gzip_file: Path) -> None:
    '''The info command MUST support compressed files, including by format alias.'''
    result = CliRunner().invoke(info, (*fmt, str(gzip_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == yaml.safe_load(GZip(gzip_file).yaml)


def test_info_json(zip_file: Path) -> None:
    '''Structured output formats MUST be supported through the top-level group.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'container', 'info', str(zip_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout) == {'path': str(zip_file), 'format': 'zip'}


def test_info_exclude_formats(zip_file: Path) -> None:
    '''The info command MUST NOT detect containers as a format listed in --exclude-container-formats.'''
    result = CliRunner().invoke(info, ('--exclude-container-formats', 'zip', str(zip_file)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED


def test_info_bad_container(gzip_file: Path) -> None:
    '''Containers that cannot be parsed as the requested format MUST exit with the bad-container status.'''
    result = CliRunner().invoke(info, ('--format', 'zip', str(gzip_file)))
    assert result.exit_code == ExitStatus.BAD_CONTAINER
