# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the patch information command.'''

import json

from typing import TYPE_CHECKING

import pytest
import yaml

lazy from click.testing import CliRunner

lazy from frit.core.file.patch import load_patch
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.patch.info import info
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@pytest.mark.parametrize('fmt', ((), ('--format', 'ips')))
def test_info(fmt: tuple[str, ...], ips_file: Path) -> None:
    '''The info command MUST print the YAML information for the patch.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'patch', 'info', *fmt, str(ips_file)))
    assert result.exit_code == 0, result.output
    assert yaml.safe_load(result.output) == load_patch(ips_file, IPSPatch).serializable_info


@pytest.mark.parametrize(('output_format', 'load'), (('yaml', yaml.safe_load), ('json', json.loads), ('json-terse', json.loads)))
def test_info_missing_values(output_format: str, load: Callable[[str], object], ips_file: Path) -> None:
    '''Missing values MUST be present as null in structured output, and as the string 'None' in human output.'''
    result = CliRunner().invoke(CLI, ('--output-format', output_format, 'patch', 'info', str(ips_file)))
    assert result.exit_code == 0, result.output
    data = load(result.stdout)
    assert isinstance(data, dict)
    assert 'patched_file_size' in data
    assert data['patched_file_size'] is None

    human = CliRunner().invoke(CLI, ('patch', 'info', str(ips_file)))
    assert human.exit_code == 0, human.output
    assert 'patched_file_size: None\n' in human.stdout


def test_info_exclude_formats(ips_file: Path) -> None:
    '''The info command MUST NOT detect patches as a format listed in --exclude-patch-formats.'''
    result = CliRunner().invoke(info, ('--exclude-patch-formats', 'ips', str(ips_file)))
    assert result.exit_code == ExitStatus.AUTODETECTION_FAILED


def test_info_patch_limits(ips_file: Path, tmp_path: Path) -> None:
    '''The info command MUST enforce the configured `limits.patch` resource limits.'''
    cfg = tmp_path / 'config.yaml'
    cfg.write_text('version: 1\nlimits:\n  patch:\n    max-patch-size: 1\n', encoding='utf-8')

    limited = CliRunner().invoke(CLI, ('--config-file', str(cfg), 'patch', 'info', str(ips_file)))
    assert limited.exit_code == ExitStatus.BAD_PATCH

    cfg.write_text('version: 1\nlimits:\n  patch:\n    max-patch-size: -1\n', encoding='utf-8')
    unlimited = CliRunner().invoke(CLI, ('--config-file', str(cfg), 'patch', 'info', str(ips_file)))
    assert unlimited.exit_code == 0, unlimited.output
