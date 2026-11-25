# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the configuration check command.'''

import json

lazy from pathlib import Path

import pytest

lazy from click.testing import CliRunner

lazy from frit.frontend.cli.config.check import check
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus


def test_check_valid(tmp_path: Path) -> None:
    '''A valid configuration file given with `--config-file` MUST be reported as valid.'''
    config = tmp_path / 'frit.toml'
    config.write_text('version = 0\n[logging]\nlevel = "info"\n')
    result = CliRunner().invoke(CLI, ('-c', str(config), 'config', 'check'))
    assert result.exit_code == 0, result.output
    assert result.stdout == f'{config} is valid\n'


@pytest.mark.parametrize('content', ('version: 1\n', 'version: [0\n', 'logging: {}\n'))
def test_check_invalid(content: str, config_home: Path, tmp_path: Path) -> None:
    '''Invalid configuration files MUST be reported on stderr with the BAD_CONFIGURATION exit status.'''
    config = tmp_path / 'frit.yaml'
    config.write_text(content)
    result = CliRunner().invoke(CLI, ('-c', str(config), 'config', 'check'))
    assert result.exit_code == ExitStatus.BAD_CONFIGURATION, result.output
    assert result.stdout == ''
    assert str(config) in result.stderr

    (config_home / 'config.yaml').write_text(content)
    result = CliRunner().invoke(CLI, ('config', 'check'))
    assert result.exit_code == ExitStatus.BAD_CONFIGURATION, result.output
    assert str(config_home / 'config.yaml') in result.stderr


def test_check_plugins_not_loaded(tmp_path: Path) -> None:
    '''Plugin modules listed in the configuration MUST NOT be loaded when checking it.'''
    config = tmp_path / 'frit.yaml'
    config.write_text('version: 0\nplugins:\n  _frit_test_missing_module: true\n')
    result = CliRunner().invoke(CLI, ('-c', str(config), 'config', 'check'))
    assert result.exit_code == 0, result.output
    assert result.stdout == f'{config} is valid\n'


def test_check_search(config_home: Path) -> None:
    '''The configuration file found in the user configuration directory MUST be checked when none is given.'''
    (config_home / 'config.json').write_text(json.dumps({'version': 0}))
    for command, arguments in ((CLI, ('config', 'check')), (check, ())):
        result = CliRunner().invoke(command, arguments)
        assert result.exit_code == 0, result.output
        assert result.stdout == f'{config_home / "config.json"} is valid\n'


def test_check_missing(config_home: Path) -> None:
    '''The absence of a configuration file MUST be reported as success.'''
    result = CliRunner().invoke(CLI, ('config', 'check'))
    assert result.exit_code == 0, result.output
    assert result.stdout == 'No configuration file found; the default configuration is used\n'


def test_check_output_format(tmp_path: Path) -> None:
    '''The result MUST be written in the selected output format.'''
    config = tmp_path / 'frit.yaml'
    config.write_text('version: 0\n')
    result = CliRunner().invoke(CLI, ('--output-format', 'json', '-c', str(config), 'config', 'check'))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == f'{config} is valid'
