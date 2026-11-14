# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Pydantic models describing the structure of frit configuration files.

Pydantic models do not use `__slots__`, as Pydantic stores field values in the instance `__dict__`.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'pathlib',
    'pydantic',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, ValidationInfo, field_validator

if TYPE_CHECKING:
    from typing import Final

type LogLevel = Literal['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', 'NONE']

#: Key in the Pydantic validation context holding the directory that relative paths are resolved against.
BASE_DIR_KEY: Final = 'base_dir'


class _Model(BaseModel):
    '''Base class for configuration models, which are immutable and reject unknown keys.'''

    model_config = ConfigDict(extra='forbid', frozen=True)


class LoggingConfig(_Model):
    '''Logging configuration, corresponding to the `--log-file` and `--log-level` CLI options.'''

    #: File to write log messages to, or `None` to only log to the console.
    #: Relative paths are resolved against the directory containing the configuration file.
    file: Path | None = None
    #: Lowest level of log messages to emit, or `NONE` to disable logging. Matched case-insensitively.
    level: LogLevel = 'NONE'

    @field_validator('file', mode='after')
    @classmethod
    def _resolve_file(cls: type[LoggingConfig], value: Path | None, info: ValidationInfo) -> Path | None:
        base_dir = info.context.get(BASE_DIR_KEY) if isinstance(info.context, dict) else None
        if value is None or base_dir is None:
            return value
        return Path(base_dir) / value

    @field_validator('level', mode='before')
    @classmethod
    def _normalize_level(cls: type[LoggingConfig], value: object) -> object:
        return value.upper() if isinstance(value, str) else value


class Config(_Model):
    '''Top-level frit configuration.'''

    #: Version of the configuration format. Only version 0 currently exists.
    version: Literal[0]
    logging: LoggingConfig = LoggingConfig()

    @field_validator('version', mode='before')
    @classmethod
    def _check_version_type(cls: type[Config], value: object) -> object:
        # Lax validation would otherwise accept values such as `false` and `0.0` as version 0.
        if type(value) is not int:
            raise ValueError('version must be an integer')
        return value
