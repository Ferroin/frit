# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the top-level CLI command group.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'frit.cli.core',
    'frit.core.version',
    'json',
    'logging.config',
    'pathlib',
    'pytest',
    'typing',
    'yaml',
)

import json
import logging.config

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml

from click.testing import CliRunner

from frit.cli.core import CLI
from frit.core.version import VERSION

if TYPE_CHECKING:
    from typing import Final


@pytest.fixture
def configs(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    '''Record logging configurations instead of applying them to the test process.'''
    recorded: list[object] = []
    monkeypatch.setattr(logging.config, 'dictConfig', recorded.append)
    return recorded


@pytest.mark.parametrize('arguments', (
    (),
    ('--log-level', 'none'),
    ('--log-file', 'frit.log'),
    ('--log-file', 'frit.log', '--log-level', 'none'),
))
def test_no_logging(arguments: tuple[str, ...], configs: list[object]) -> None:
    '''Logging MUST NOT be configured by default or when the log level is NONE.'''
    result = CliRunner().invoke(CLI, (*arguments, 'version'))
    assert result.exit_code == 0, result.output
    assert result.output == f'frit {VERSION}\n'
    assert configs == []


@pytest.mark.parametrize('level', ('debug', 'INFO', 'Warning', 'ERROR', 'critical'))
def test_logging(level: str, configs: list[object]) -> None:
    '''Specifying a log level MUST configure console logging at that level.'''
    result = CliRunner().invoke(CLI, ('-l', level, 'version'))
    assert result.exit_code == 0, result.output
    assert configs == [{
        'version': 1,
        'formatters': {
            'basic': {
                'format': '%(asctime)s %(levelname)-7s %(name)-20s %(message)s',
                'datefmt': '%Y-%m-%d %H:%M:%S',
            },
        },
        'handlers': {
            'console': {
                'class': 'logging.StreamHandler',
                'formatter': 'basic',
                'level': level.upper(),
            },
        },
        'root': {
            'handlers': ['console'],
            'level': level.upper(),
        },
        'disable_existing_loggers': False,
    }]


@pytest.mark.parametrize('level', ('debug', 'INFO', 'Warning', 'ERROR', 'critical'))
def test_logging_file(level: str, configs: list[object], tmp_path: Path) -> None:
    '''Specifying a log file and level MUST configure file logging at that level and console logging for errors.'''
    log_file = tmp_path / 'frit.log'
    result = CliRunner().invoke(CLI, ('-l', level, '--log-file', str(log_file), 'version'))
    assert result.exit_code == 0, result.output
    assert configs == [{
        'version': 1,
        'formatters': {
            'basic': {
                'format': '%(asctime)s %(levelname)-7s %(name)-20s %(message)s',
                'datefmt': '%Y-%m-%d %H:%M:%S',
            },
        },
        'handlers': {
            'console': {
                'class': 'logging.StreamHandler',
                'formatter': 'basic',
                'level': 'ERROR',
            },
            'file': {
                'class': 'logging.FileHandler',
                'filename': log_file,
                'formatter': 'basic',
                'level': level.upper(),
            },
        },
        'root': {
            'handlers': ['console', 'file'],
            'level': 'ERROR' if level.upper() == 'CRITICAL' else level.upper(),
        },
        'disable_existing_loggers': False,
    }]


def test_log_file_directory(tmp_path: Path) -> None:
    '''Specifying a directory as a log file MUST be rejected.'''
    result = CliRunner().invoke(CLI, ('--log-file', str(tmp_path), 'version'))
    assert result.exit_code == 2


def test_lazy_commands() -> None:
    '''The top-level group MUST provide the patch, rom, and version commands.'''
    result = CliRunner().invoke(CLI, ('help',))
    assert result.exit_code == 0, result.output
    for name in ('help', 'patch', 'rom', 'version'):
        assert f'\n  {name} ' in result.output


@pytest.mark.parametrize(('arguments', 'expected'), (
    ((), f'frit {VERSION}\n'),
    (('--output-format', 'human'), f'frit {VERSION}\n'),
    (('--output-format', 'YAML'), f"--- 'frit {VERSION}'\n...\n"),
    (('--output-format', 'json'), json.dumps(f'frit {VERSION}') + '\n'),
    (('--output-format', 'json-terse'), json.dumps(f'frit {VERSION}') + '\n'),
))
def test_output_format(arguments: tuple[str, ...], expected: str) -> None:
    '''The global output format option MUST default to human and apply to subcommand output.'''
    result = CliRunner().invoke(CLI, (*arguments, 'version'))
    assert result.exit_code == 0, result.output
    assert result.stdout == expected


def test_output_format_structured() -> None:
    '''Structured output in every format MUST describe the same data as the human-friendly YAML output.'''
    human = yaml.safe_load(CliRunner().invoke(CLI, ('rom', 'format', 'list')).stdout)
    for output_format, load in (('yaml', yaml.safe_load), ('json', json.loads), ('json-terse', json.loads)):
        result = CliRunner().invoke(CLI, ('--output-format', output_format, 'rom', 'format', 'list'))
        assert result.exit_code == 0, result.output
        assert load(result.stdout) == human


def test_output_format_invalid() -> None:
    '''Unsupported output formats MUST be rejected.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'toml', 'version'))
    assert result.exit_code == 2
