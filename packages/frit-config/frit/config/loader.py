# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Location and loading of frit configuration files.

Configuration files are named `config` with an extension selecting their format, and are searched for in the
platform-specific user configuration directory for frit. When several exist, the first one found in the order
`config.yaml`, `config.yml`, `config.toml`, `config.json` is used.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.config.model',
    'json',
    'pathlib',
    'platformdirs',
    'pydantic',
    'tomllib',
    'typing',
    'yaml',
)

import json
import tomllib

from pathlib import Path
from typing import TYPE_CHECKING

import platformdirs
import yaml

from pydantic import ValidationError

from .model import BASE_DIR_KEY, Config

if TYPE_CHECKING:
    from typing import Final

#: Configuration file names in order of precedence.
CONFIG_FILE_NAMES: Final = ('config.yaml', 'config.yml', 'config.toml', 'config.json')


class ConfigError(Exception):
    '''Raised when a configuration file cannot be read, parsed, or validated.'''


def config_dir() -> Path:
    '''Return the platform-specific user configuration directory for frit.'''
    return platformdirs.user_config_path('frit', None, roaming=True)


def find_config_file(directory: Path | None = None) -> Path | None:
    '''Return the highest-precedence configuration file in `directory`, or `None` if there is none.

    `directory` defaults to the directory returned by `config_dir()`.
    '''
    directory = config_dir() if directory is None else directory
    return next((path for name in CONFIG_FILE_NAMES if (path := directory / name).is_file()), None)


def load_config_file(path: Path) -> Config:
    '''Load and validate the configuration file at `path`, whose format is selected by its extension.

    Relative paths in the configuration are resolved against the directory containing `path`.
    '''
    try:
        match path.suffix.lower():
            case '.yaml' | '.yml':
                data = yaml.safe_load(path.read_text(encoding='utf-8'))
            case '.toml':
                data = tomllib.loads(path.read_text(encoding='utf-8'))
            case '.json':
                data = json.loads(path.read_text(encoding='utf-8'))
            case _:
                raise ConfigError(f'{path}: unsupported configuration file extension {path.suffix!r}')
    except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError) as e:
        raise ConfigError(f'{path}: {e}') from e

    try:
        return Config.model_validate(data, context={BASE_DIR_KEY: path.parent})
    except ValidationError as e:
        raise ConfigError(f'{path}: {e}') from e


def load_config(path: Path | None = None) -> Config:
    '''Load the configuration file at `path`, or the one found by `find_config_file()` if `path` is `None`.

    The default configuration is returned when `path` is `None` and no configuration file is found.
    '''
    path = find_config_file() if path is None else path
    return Config(version=0) if path is None else load_config_file(path)
