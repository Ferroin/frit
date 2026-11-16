# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the DAT information command.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'frit.cli.core',
    'frit.cli.dat.info',
    'frit.cli.util',
    'frit.dat.formats.logiqx',
    'gzip',
    'json',
    'pytest',
    'typing',
    'yaml',
)

import gzip
import json

from typing import TYPE_CHECKING

import pytest
import yaml

from click.testing import CliRunner

from frit.cli.core import CLI
from frit.cli.dat.info import info
from frit.cli.util import ExitStatus
from frit.dat.formats.logiqx import LogiqxDAT

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final


@pytest.mark.parametrize('fmt', ((), ('--format', 'logiqx')))
def test_info(fmt: tuple[str, ...], dat_file: Path) -> None:
    '''The info command MUST print the YAML information for the DAT.'''
    result = CliRunner().invoke(info, (*fmt, str(dat_file)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == yaml.safe_load(LogiqxDAT(dat_file).yaml)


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
