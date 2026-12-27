# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Location and loading of frit configuration files.

Configuration files are named `config` with an extension selecting their format, and are searched for in the
platform-specific user configuration directory for frit. When several exist, the first one found in the order
`config.yaml`, `config.yml`, `config.toml`, `config.json` is used.
'''

from typing import TYPE_CHECKING, Self
lazy import json
lazy import tomllib

lazy from pathlib import Path

lazy import platformdirs
lazy import yaml

lazy from pydantic import ValidationError
lazy from yaml.error import MarkedYAMLError

from frit.core.types.exceptions import FRITException

lazy from .model import BASE_DIR_KEY, CONFIG_VERSION, Config

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

#: Configuration file names in order of precedence.
CONFIG_FILE_NAMES: Final = ('config.yaml', 'config.yml', 'config.toml', 'config.json')


class ConfigError(FRITException):
    '''Raised when a configuration file cannot be read, parsed, or validated.'''
    __slots__ = ('reason',)

    def __init__(self: Self, message: str, *, reason: str = 'Could not load configuration') -> None:
        super().__init__(message)
        self.reason = reason
        '''The path-free diagnostic suitable for reporting a file submission error.'''

    def __reduce__(self: Self) -> tuple[Callable[[type[ConfigError], str, str], ConfigError], tuple[type[Self], str, str], dict[str, object] | None]:
        return _restore_config_error, (type(self), str(self), self.reason), self.__dict__ or None


def _restore_config_error(cls: type[ConfigError], message: str, reason: str) -> ConfigError:
    '''Reconstruct a pickled `ConfigError`, as pickle cannot pass keyword arguments to its class directly.'''
    return cls(message, reason=reason)


def _parse_reason(error: Exception, /) -> str:
    if isinstance(error, json.JSONDecodeError):
        return f'{error.msg} (line {error.lineno}, column {error.colno})'
    if isinstance(error, tomllib.TOMLDecodeError):
        # TOML messages can include a submitted character or key.
        reason = 'Duplicate TOML table declaration' if error.msg.startswith('Cannot declare ') else 'Invalid TOML syntax'
        return f'{reason} (line {error.lineno}, column {error.colno})'
    if isinstance(error, MarkedYAMLError) and (mark := error.problem_mark) is not None:
        # YAML errors can quote source text, key names, or scalar values.
        return f'Invalid YAML ({type(error).__name__}) at line {mark.line + 1}, column {mark.column + 1}'
    if isinstance(error, OSError):
        return 'Could not read the configuration file'
    if isinstance(error, UnicodeDecodeError):
        return f'Invalid UTF-8 at byte {error.start + 1}'
    return 'Invalid configuration syntax'


def _validation_reason(error: ValidationError, /) -> str:
    details: list[str] = []
    for issue in error.errors(include_input=False, include_context=False, include_url=False):
        loc = issue['loc']
        # Plugin mapping keys come from the submitted data.
        if loc and loc[0] == 'plugins':
            loc = loc[:1]
        field = '.'.join(map(str, loc)) or 'configuration'
        # Custom validators can interpolate submitted values in their messages.
        msg = 'Invalid value' if issue['type'] == 'value_error' else issue['msg']
        details.append(f'{field}: {msg}')
    return '; '.join(dict.fromkeys(details))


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
                raise ConfigError(
                    f'{path}: unsupported configuration file extension {path.suffix!r}',
                    reason='Unsupported configuration file extension (use YAML, TOML, or JSON)',
                )
    except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError) as e:
        raise ConfigError(f'{path}: {e}', reason=_parse_reason(e)) from e

    try:
        return Config.model_validate(data, context={BASE_DIR_KEY: path.parent})
    except ValidationError as e:
        raise ConfigError(f'{path}: {e}', reason=_validation_reason(e)) from e


def load_config(path: Path | None = None) -> Config:
    '''Load the configuration file at `path`, or the one found by `find_config_file()` if `path` is `None`.

    The default configuration is returned when `path` is `None` and no configuration file is found.
    '''
    path = find_config_file() if path is None else path
    return Config(version=CONFIG_VERSION) if path is None else load_config_file(path)
