# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the container information command.'''

from typing import TYPE_CHECKING
lazy import json

import pytest
lazy import yaml

lazy from click.testing import CliRunner

lazy from frit.core.file.container.gzip import GZip
lazy from frit.core.file.container.zip import Zip
lazy from frit.frontend.cli.container.info import info
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('fmt', ((), ('--format', 'zip')))
def test_info_zip(fmt: tuple[str, ...], zip_file: Path) -> None:
    '''The info command MUST print the YAML information for the container.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'container', 'info', *fmt, str(zip_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == Zip(zip_file).serializable_info


@pytest.mark.parametrize('fmt', ((), ('--format', 'gz')))
def test_info_gzip(fmt: tuple[str, ...], gzip_file: Path) -> None:
    '''The info command MUST support compressed files, including by format alias.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'container', 'info', *fmt, str(gzip_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == GZip(gzip_file).serializable_info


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
