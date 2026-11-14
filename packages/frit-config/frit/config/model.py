# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Pydantic models describing the structure of frit configuration files.

Pydantic models do not use `__slots__`, as Pydantic stores field values in the instance `__dict__`.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.container',
    'frit.core.file.patch',
    'frit.core.registry',
    'pathlib',
    'pydantic',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationInfo, field_validator

from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
from frit.core.file.patch import REGISTRY as PATCH_REGISTRY
from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Final

type LogLevel = Literal['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', 'NONE']

#: Key in the Pydantic validation context holding the directory that relative paths are resolved against.
BASE_DIR_KEY: Final = 'base_dir'


class _Model(BaseModel):
    '''Base class for configuration models, which are immutable and reject unknown keys.'''

    model_config = ConfigDict(extra='forbid', frozen=True, serialize_by_alias=True)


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


def _canonical_ids(value: tuple[str, ...], choices: Iterable[str], kind: str) -> tuple[str, ...]:
    '''Return `value` with each format ID matched against `choices` ignoring case and replaced by its canonical form.'''
    lookup = {x.lower(): x for x in choices}

    if unknown := [x for x in value if x.lower() not in lookup]:
        raise ValueError(f'Unknown {kind} format IDs: {", ".join(unknown)}')

    return tuple(lookup[x.lower()] for x in value)


class ExcludeFormatsConfig(_Model):
    '''Formats to never use, corresponding to the `--exclude-*-formats` CLI options.

    Each list holds format IDs, which are matched case-insensitively against the known IDs of that kind of format,
    including aliases, and normalized to their canonical form. An empty list excludes no formats.
    '''

    #: ROM format IDs to exclude, corresponding to the `--exclude-rom-formats` CLI option.
    rom: tuple[str, ...] = ()
    #: Patch format IDs to exclude, corresponding to the `--exclude-patch-formats` CLI option.
    patch: tuple[str, ...] = ()
    #: Container format IDs to exclude, corresponding to the `--exclude-container-formats` CLI option.
    container: tuple[str, ...] = ()

    @field_validator('rom', mode='after')
    @classmethod
    def _check_rom(cls: type[ExcludeFormatsConfig], value: tuple[str, ...]) -> tuple[str, ...]:
        return _canonical_ids(value, (*FORMAT_REGISTRY.formats, *FORMAT_REGISTRY.compound, *FORMAT_REGISTRY.aliases), 'ROM')

    @field_validator('patch', mode='after')
    @classmethod
    def _check_patch(cls: type[ExcludeFormatsConfig], value: tuple[str, ...]) -> tuple[str, ...]:
        return _canonical_ids(value, (*PATCH_REGISTRY, *PATCH_REGISTRY.aliases), 'patch')

    @field_validator('container', mode='after')
    @classmethod
    def _check_container(cls: type[ExcludeFormatsConfig], value: tuple[str, ...]) -> tuple[str, ...]:
        return _canonical_ids(value, (*CONTAINER_REGISTRY, *CONTAINER_REGISTRY.aliases), 'container')


class MCPConfig(_Model):
    '''Configuration specific to the frit MCP server frontend.'''

    model_config = ConfigDict(extra='forbid', frozen=True, populate_by_name=True, serialize_by_alias=True)

    #: Tools to disable, by name. Written as `disabled-tools` in configuration files.
    disabled_tools: tuple[str, ...] = Field(default=(), alias='disabled-tools')
    #: Default transport: 'stdio' or 'http'.
    transport: Literal['stdio', 'http'] = 'stdio'
    #: Host for HTTP transport.
    host: str = '127.0.0.1'
    #: Port for HTTP transport.
    port: int = 8000


class CliConfig(_Model):
    '''Configuration specific to the `frit.cli` frontend.'''

    #: Whether to automatically softpatch ROMs with discovered patches by default, corresponding to the
    #: `--autopatch/--no-autopatch` CLI options. Only boolean values are accepted.
    autopatch: StrictBool = True


class Config(_Model):
    '''Top-level frit configuration.'''

    version: Literal[0]
    logging: LoggingConfig = LoggingConfig()
    exclude_formats: ExcludeFormatsConfig = Field(default=ExcludeFormatsConfig(), alias='exclude-formats')
    mcp: MCPConfig | None = None
    cli: CliConfig = CliConfig()

    @field_validator('version', mode='before')
    @classmethod
    def _check_version_type(cls: type[Config], value: object) -> object:
        # Lax validation would otherwise accept values such as `false` and `0.0` as version 0.
        if type(value) is not int:
            raise ValueError('version must be an integer')
        return value
