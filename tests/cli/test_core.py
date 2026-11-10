# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the top-level CLI command group.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'frit.cli.core',
    'frit.core.version',
    'logging.config',
    'pytest',
    'typing',
)

import logging.config

from typing import TYPE_CHECKING

import pytest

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


@pytest.mark.parametrize('arguments', ((), ('--log-level', 'none')))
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


def test_lazy_commands() -> None:
    '''The top-level group MUST provide the patch, rom, and version commands.'''
    result = CliRunner().invoke(CLI, ('help',))
    assert result.exit_code == 0, result.output
    for name in ('help', 'patch', 'rom', 'version'):
        assert f'\n  {name} ' in result.output
