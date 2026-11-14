# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the configuration models.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.config.model',
    'pathlib',
    'pydantic',
    'pytest',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pydantic import ValidationError

from frit.config.model import BASE_DIR_KEY, Config, LoggingConfig

if TYPE_CHECKING:
    from typing import Final


def test_defaults() -> None:
    '''Only the version MUST be required, and logging MUST be disabled by default.'''
    config = Config.model_validate({'version': 0})
    assert config.logging == LoggingConfig(file=None, level='NONE')


@pytest.mark.parametrize('data', (
    {},
    {'version': 1},
    {'version': '0'},
    {'version': False},
    {'version': 0.0},
    {'version': None},
))
def test_invalid_version(data: dict[str, object]) -> None:
    '''The version MUST be present and MUST be the integer 0.'''
    with pytest.raises(ValidationError):
        Config.model_validate(data)


@pytest.mark.parametrize('data', (
    {'version': 0, 'unknown': 1},
    {'version': 0, 'logging': {'unknown': 1}},
    {'version': 0, 'logging': {'level': 'VERBOSE'}},
    {'version': 0, 'logging': {'level': 10}},
    {'version': 0, 'logging': []},
))
def test_invalid(data: dict[str, object]) -> None:
    '''Unknown keys and invalid values MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate(data)


@pytest.mark.parametrize('level', ('debug', 'INFO', 'Warning', 'error', 'CRITICAL', 'none'))
def test_level(level: str) -> None:
    '''Log levels MUST be matched case-insensitively and normalized to upper case.'''
    config = Config.model_validate({'version': 0, 'logging': {'level': level}})
    assert config.logging.level == level.upper()


def test_file_without_context() -> None:
    '''Log file paths MUST be left unchanged when no base directory is given.'''
    config = Config.model_validate({'version': 0, 'logging': {'file': 'frit.log'}})
    assert config.logging.file == Path('frit.log')


def test_file_relative(tmp_path: Path) -> None:
    '''Relative log file paths MUST be resolved against the base directory.'''
    config = Config.model_validate({'version': 0, 'logging': {'file': 'frit.log'}}, context={BASE_DIR_KEY: tmp_path})
    assert config.logging.file == tmp_path / 'frit.log'


def test_file_absolute(tmp_path: Path) -> None:
    '''Absolute log file paths MUST NOT be changed by the base directory.'''
    log_file = tmp_path / 'logs' / 'frit.log'
    config = Config.model_validate({'version': 0, 'logging': {'file': str(log_file)}}, context={BASE_DIR_KEY: Path('/elsewhere')})
    assert config.logging.file == log_file


def test_file_none_with_context(tmp_path: Path) -> None:
    '''An explicit null log file MUST remain unset when a base directory is given.'''
    config = Config.model_validate({'version': 0, 'logging': {'file': None}}, context={BASE_DIR_KEY: tmp_path})
    assert config.logging.file is None


def test_frozen() -> None:
    '''Configuration objects MUST be immutable.'''
    config = Config(version=0)
    with pytest.raises(ValidationError):
        setattr(config, 'version', 0)
