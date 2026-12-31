# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Pydantic models describing the structure of frit configuration files.

Pydantic models do not use `__slots__`, as Pydantic stores field values in the instance `__dict__`.

Every option is documented with the `description` of its field, which frontends show to users configuring FRIT, so it
describes the option as it is written in configuration files, such as `null` and `-1` rather than `None`.
'''

import logging
import re

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, cast
lazy import os

lazy from decimal import Decimal
lazy from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, StrictBool, StrictFloat, StrictInt, ValidationInfo, field_validator, model_validator
lazy import platformdirs

from frit.core.file import DEFAULT_CHANGE_CHECK_INTERVAL
from frit.core.file.expansion import DEFAULT_MAX_EXPANDED_SIZE
from frit.core.file.patch import DEFAULT_LIMITS, PatchLimits
from frit.core.file.tempfile import DEFAULT_COMPRESSION_LEVEL, DEFAULT_MAX_MEMORY_SIZE
from frit.core.rom.hash import DEFAULT_HASHES, HASH_SELECTORS, OPTIONAL_HASHES, normalize_hash_names
from frit.core.sqlite import DEFAULT_JOURNAL_SIZE_LIMIT, JournalMode

lazy from . import SizeUnit

if TYPE_CHECKING:
    from typing import Final, Self

type LogLevel = Literal['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', 'NONE']

#: Default for `MCPConfig.max_cat_size`.
MAX_CAT_SIZE: Final = 16 << 20
#: Default for `MCPConfig.max_submission_size`.
MAX_SUBMISSION_SIZE: Final = 16 << 30
#: Number of submissions kept by default for each worker process, see `SubmissionCacheConfig.max_entries()`.
SUBMISSION_ENTRIES_PER_WORKER: Final = 2
#: Largest default disk usage of the submission cache, see `SubmissionCacheConfig.max_disk_usage()`.
SUBMISSION_DISK_USAGE_MAX: Final = 64 << 30
#: Default disk usage of the submission cache as a fraction of the size of its filesystem, as `(numerator, denominator)`.
SUBMISSION_DISK_USAGE_FRACTION: Final = (1, 10)

#: Smallest and largest default number of reader threads, see `ConcurrencyConfig.reader_threads`.
DEFAULT_READERS_RANGE: Final = (2, 8)
#: Largest default number of worker processes, see `ConcurrencyConfig.worker_processes`.
DEFAULT_WORKERS_MAX: Final = 4

#: Default for `DatCacheConfig.disk_entries`.
DAT_DISK_ENTRIES: Final = 1000

#: Default for `DatCacheConfig.mem_entries`.
DAT_MEM_ENTRIES: Final = 16

#: Smallest and largest default size of the ROM cache, see `CacheConfig.rom_settings()`.
ROM_CACHE_SIZE_RANGE: Final = (256 << 20, 1 << 30)
#: Default size of the ROM cache as a fraction of the size of its filesystem, as `(numerator, denominator)`.
ROM_CACHE_SIZE_FRACTION: Final = (1, 100)
#: Default for `ROMCacheConfig.min_hash_size`.
ROM_CACHE_MIN_HASH_SIZE: Final = 64 << 10

#: Top-level sections that have been removed, and where their options went.
_REMOVED_SECTIONS: Final = frozendict({
    'libretro': (
        'configure the libretro database with the `libretro` plugin of `frit.core.dat.databases` in the `plugins` section, '
        'where `source_url` replaces `db-source` and `discover_paths` replaces `local-db`.'
    ),
    'retroachievements': (
        'configure the RetroAchievements database with the `retroachievements` plugin of `frit.core.dat.databases` in the '
        '`plugins` section, which accepts `api_key`, `max_outstanding_requests`, `requests_per_second`, and `discover_paths` '
        'in place of `local-db`.'
    ),
})

#: Description of the values accepted by byte size options, shared by their descriptions.
_SIZE_DESCRIPTION: Final = 'A byte count or a size string such as `64MiB`'

#: Key in the Pydantic validation context holding the directory that relative paths are resolved against.
BASE_DIR_KEY: Final = 'base_dir'


_LOGGER: Final = logging.getLogger(__name__)

#: Current configuration schema version.
CONFIG_VERSION: Final[Literal[1]] = 1


class _Model(BaseModel):
    '''Base class for immutable configuration models that warn about unknown keys.'''

    model_config = ConfigDict(extra='ignore', frozen=True, serialize_by_alias=True)

    @model_validator(mode='before')
    @classmethod
    def _warn_unknown_keys(cls: type[Self], data: object) -> object:
        if isinstance(data, dict):
            known = {field.alias or name for name, field in cls.model_fields.items()}
            if cls.model_config.get('populate_by_name'):
                known.update(cls.model_fields)
            for key in data:
                if key not in known:
                    _LOGGER.warning(f'Unrecognized configuration key {key!r} in {cls.__name__}')
        return data


class ConfigChanges(BaseModel):
    '''A JSON object containing changes to merge into an existing configuration document.'''

    model_config = ConfigDict(extra='forbid', frozen=True, serialize_by_alias=True)

    changes: str = Field(description='JSON object of configuration settings to update. Omit credentials.')


def _resolve_path(value: Path | None, info: ValidationInfo) -> Path | None:
    '''Resolve a relative path against `BASE_DIR_KEY` in the validation context when both are present.'''
    base_dir = info.context.get(BASE_DIR_KEY) if isinstance(info.context, dict) else None
    if value is None or base_dir is None:
        return value
    return Path(base_dir) / value


class LoggingConfig(_Model):
    '''Logging configuration, corresponding to the `--log-file` and `--log-level` CLI options.'''

    file: Path | None = Field(default=None, description=(
        'File to write log messages to instead of the console, or `null` to log to the console. Missing '
        'directories leading to it are created. Relative paths are relative to the directory of the configuration file.'
    ))
    level: LogLevel | None = Field(default=None, description=(
        'Lowest level of log messages to show: `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`, or `NONE` to disable '
        'logging. Matched ignoring case. `null` uses the default of the frontend, which is `WARNING` for the CLI and `INFO` '
        'for the MCP server.'
    ))

    @field_validator('file', mode='after')
    @classmethod
    def _resolve_file(cls: type[LoggingConfig], value: Path | None, info: ValidationInfo) -> Path | None:
        return _resolve_path(value, info)

    @field_validator('level', mode='before')
    @classmethod
    def _normalize_level(cls: type[LoggingConfig], value: object) -> object:
        return value.upper() if isinstance(value, str) else value


class ExcludeFormatsConfig(_Model):
    '''Formats to never use, corresponding to the `--exclude-*-formats` CLI options.

    Each list holds format IDs or aliases of that kind of format. They are not checked here, as formats may be provided by
    plugins that are not loaded yet. Instead, frontends normalize them with the `normalize_excluded()` method of the
    respective format registry, which matches them case-insensitively and warns about unknown IDs. An empty list excludes no
    formats.
    '''

    rom: tuple[str, ...] = Field(default=(), description=(
        'IDs or aliases of ROM formats never to detect. The default for the `--exclude-rom-formats` option.'
    ))
    patch: tuple[str, ...] = Field(default=(), description=(
        'IDs or aliases of patch formats never to use. The default for the `--exclude-patch-formats` option.'
    ))
    container: tuple[str, ...] = Field(default=(), description=(
        'IDs or aliases of container formats never to use. The default for the `--exclude-container-formats` option.'
    ))
    dat: tuple[str, ...] = Field(default=(), description=(
        'IDs or aliases of DAT formats never to use. The default for the `--exclude-dat-formats` option.'
    ))


#: Configuration of a single plugin: a mapping of options passed to the plugin, `true` to enable it without options, or
#: `false` or `null` to disable it.
type PluginSettings = StrictBool | None | frozendict[str, Any]

#: Configuration of a plugin module: a mapping of plugin IDs to `PluginSettings`, `true` to enable all its plugins without
#: options, or `false` or `null` to disable the module. Plugins that are not listed are enabled without options.
type PluginModuleSettings = StrictBool | None | frozendict[str, PluginSettings]

_MODULE_NAME_RE: Final = re.compile(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*')


_SIZE_RE: Final = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s*$')
_SIZE_UNITS: Final = frozendict({
    '': 1,
    'b': 1,
    'k': 1 << 10,
    'ki': 1 << 10,
    'kib': 1 << 10,
    'kb': 1000,
    'm': 1 << 20,
    'mi': 1 << 20,
    'mib': 1 << 20,
    'mb': 1000 ** 2,
    'g': 1 << 30,
    'gi': 1 << 30,
    'gib': 1 << 30,
    'gb': 1000 ** 3,
    't': 1 << 40,
    'ti': 1 << 40,
    'tib': 1 << 40,
    'tb': 1000 ** 4,
    'p': 1 << 50,
    'pi': 1 << 50,
    'pib': 1 << 50,
    'pb': 1000 ** 5,
    'e': 1 << 60,
    'ei': 1 << 60,
    'eib': 1 << 60,
    'eb': 1000 ** 6,
})


def _parse_size_limit(value: object) -> int | None:
    '''Parse a byte-size limit from an integer, human-readable size string, `-1`, or `None`.'''
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError('limit must be a nonnegative integer, size string, -1, or None')
    if isinstance(value, int):
        if value == -1:
            return None
        if value < 0:
            raise ValueError('limit must be nonnegative, -1, or None')
        return value
    if isinstance(value, str):
        if not (match := _SIZE_RE.match(value)):
            raise ValueError(f'invalid size limit: {value!r}')
        number, unit = match.groups()
        multiplier = _SIZE_UNITS.get(unit.lower())
        if multiplier is None:
            raise ValueError(f'unknown size unit: {unit!r}')
        return int(Decimal(number) * multiplier)
    raise ValueError('limit must be a nonnegative integer, size string, -1, or None')


class PatchLimitsConfig(_Model):
    '''Resource limits for patch handling code.'''

    model_config = ConfigDict(populate_by_name=True)

    # Limits are `None` when there is no limit, which is written as `-1` or `null` in configuration files.
    max_patch_size: int | None = Field(default=DEFAULT_LIMITS.max_patch_size, alias='max-patch-size', description=(
        f'Largest size of a patch file. {_SIZE_DESCRIPTION}, or `-1` or `null` for no limit.'
    ))
    max_decoded_size: int | None = Field(default=DEFAULT_LIMITS.max_decoded_size, alias='max-decoded-size', description=(
        f'Largest size of a decoded patch payload. {_SIZE_DESCRIPTION}, or `-1` or `null` for no limit.'
    ))
    max_output_size: int | None = Field(default=DEFAULT_LIMITS.max_output_size, alias='max-output-size', description=(
        f'Largest size of a patched output file. {_SIZE_DESCRIPTION}, or `-1` or `null` for no limit.'
    ))
    max_normalization_size: int | None = Field(
        default=DEFAULT_LIMITS.max_normalization_size,
        alias='max-normalization-size',
        description=f'Largest size of a ROM that is normalized before patching. {_SIZE_DESCRIPTION}, or `-1` or `null` for no limit.',
    )
    max_records: int | None = Field(default=DEFAULT_LIMITS.max_records, alias='max-records', description=(
        'Largest number of records, entries, or windows in a patch, or `-1` or `null` for no limit. Only an integer is accepted, not '
        'a size string.'
    ))
    max_metadata_size: int | None = Field(default=DEFAULT_LIMITS.max_metadata_size, alias='max-metadata-size', description=(
        f'Largest size of a metadata field in a patch. {_SIZE_DESCRIPTION}, or `-1` or `null` for no limit.'
    ))

    @field_validator('max_patch_size', 'max_decoded_size', 'max_output_size', 'max_normalization_size', 'max_metadata_size', mode='before')
    @classmethod
    def _check_size_limit(cls: type[PatchLimitsConfig], value: object) -> int | None:
        return _parse_size_limit(value)

    @field_validator('max_records', mode='before')
    @classmethod
    def _check_max_records(cls: type[PatchLimitsConfig], value: object) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError('max-records must be a nonnegative integer, -1, or None')
        if value == -1:
            return None
        if value < 0:
            raise ValueError('max-records must be nonnegative, -1, or None')
        return value

    def to_patch_limits(self: Self) -> PatchLimits:
        '''Convert this configuration model to a `PatchLimits` instance.'''
        return PatchLimits(
            max_patch_size=self.max_patch_size,
            max_decoded_size=self.max_decoded_size,
            max_output_size=self.max_output_size,
            max_normalization_size=self.max_normalization_size,
            max_records=self.max_records,
            max_metadata_size=self.max_metadata_size,
        )


def _cpu_count() -> int:
    '''Return the number of CPUs the process may run on, which is at least 1.'''
    return os.process_cpu_count() or 1


class ConcurrencyConfig(_Model):
    '''Limits on the threads and processes frontends use to process data in parallel.

    Both options accept `-1`, the default, to use a default derived from the number of CPUs the process may run on, and
    any nonnegative integer, including ones outside of the range of those defaults. `0` runs the work on the thread or in
    the process that requested it, while positive values allow handing it off.
    '''

    readers: StrictInt = Field(default=-1, ge=-1, description=(
        'Largest number of threads used for parallel read operations, such as decompressing CHD hunks, counting the thread '
        'that started them. `-1` uses half the number of CPUs, but at least 2 and at most 8, and `0` and `1` both keep the '
        'work on the thread that started it.'
    ))
    workers: StrictInt = Field(default=-1, ge=-1, description=(
        'Largest number of worker processes used to process files and requests in parallel. `-1` uses the number of CPUs, '
        'but at most 4, and `0` does the work in the FRIT process itself.'
    ))

    @property
    def reader_threads(self: Self) -> int:
        '''The effective limit on reader threads, counting the calling thread, which is at least 1.

        The default is half the number of CPUs the process may run on, but at least 2 and at most 8.
        '''
        if self.readers == -1:
            low, high = DEFAULT_READERS_RANGE
            return min(max(_cpu_count() // 2, low), high)
        return max(self.readers, 1)

    @property
    def worker_processes(self: Self) -> int:
        '''The effective number of worker processes, where 0 means that work is done in the requesting process.

        The default is the number of CPUs the process may run on, but at most 4.
        '''
        return min(_cpu_count(), DEFAULT_WORKERS_MAX) if self.workers == -1 else self.workers


class LimitsConfig(_Model):
    '''Resource limits configuration.'''

    max_expanded_size: StrictInt | None = Field(
        default=DEFAULT_MAX_EXPANDED_SIZE, alias='max-expanded-size', ge=0, description=(
            f'Maximum decoded size of a compressed stream, archive member, or ROM payload. {_SIZE_DESCRIPTION}. '
            'Defaults to 16 GiB. Use `-1` or `null` to disable the limit.'
        ),
    )

    @field_validator('max_expanded_size', mode='before')
    @classmethod
    def _check_max_expanded_size(cls: type[LimitsConfig], value: object) -> int | None:
        return _parse_size_limit(value)

    patch: PatchLimitsConfig = Field(default=PatchLimitsConfig(), description='Limits on the resources used to handle patches.')


class SubmissionCacheConfig(_Model):
    '''Configuration of the disk cache of files submitted to the MCP server.'''

    model_config = ConfigDict(populate_by_name=True)

    path: Path | None = Field(default=None, description=(
        'Directory holding the cache, or `null` for the `mcp-submission` subdirectory of `cache.path`. Relative paths are '
        'relative to the directory of the configuration file.'
    ))
    # `None` selects the default, which is written as `-1` or `null` in configuration files.
    entries: StrictInt | None = Field(default=None, alias='max-entries', ge=-1, description=(
        'Largest number of submitted files kept, or `-1` or `null` for twice the number of worker processes set by '
        '`concurrency.workers`, or 2 when it is 0.'
    ))
    disk_usage: int | None = Field(default=None, alias='max-disk-usage', description=(
        f'Largest total size of the submitted files kept. {_SIZE_DESCRIPTION}, or `-1` or `null` for 10% of the size of the '
        'filesystem holding the cache, but at most 64GiB.'
    ))

    @field_validator('path', mode='after')
    @classmethod
    def _resolve_cache_path(cls: type[SubmissionCacheConfig], value: Path | None, info: ValidationInfo) -> Path | None:
        return _resolve_path(value, info)

    @field_validator('entries', mode='after')
    @classmethod
    def _check_entries(cls: type[SubmissionCacheConfig], value: int | None) -> int | None:
        return None if value == -1 else value

    @field_validator('disk_usage', mode='before')
    @classmethod
    def _check_disk_usage(cls: type[SubmissionCacheConfig], value: object) -> int | None:
        return _parse_size_limit(value)

    def cache_path(self: Self, cache: CacheConfig) -> Path:
        '''Return the directory holding the cache, given the `cache` section of the configuration.'''
        return self.path if self.path is not None else cache.path / 'mcp-submission'

    def max_entries(self: Self, concurrency: ConcurrencyConfig) -> int:
        '''Return the effective limit on the number of submitted files kept.'''
        return SUBMISSION_ENTRIES_PER_WORKER * max(concurrency.worker_processes, 1) if self.entries is None else self.entries

    def max_disk_usage(self: Self, filesystem_size: int) -> int:
        '''Return the effective limit on the total size of the submitted files, given the size of the filesystem holding them.'''
        if self.disk_usage is not None:
            return self.disk_usage

        numerator, denominator = SUBMISSION_DISK_USAGE_FRACTION
        return min(filesystem_size * numerator // denominator, SUBMISSION_DISK_USAGE_MAX)


class MCPConfig(_Model):
    '''Configuration specific to the frit MCP server frontend.'''

    model_config = ConfigDict(populate_by_name=True)

    disabled_tools: tuple[str, ...] = Field(default=(), alias='disabled-tools', description=(
        'Names of tools to disable. Disabled tools are left out of discovery and cannot be called.'
    ))
    transport: Literal['stdio', 'http'] = Field(default='stdio', description=(
        'Default transport: `stdio`, or `http` for streamable HTTP. The `--transport` option overrides it.'
    ))
    host: str = Field(default='127.0.0.1', description='Host the HTTP transports listen on. The `--host` option overrides it.')
    port: StrictInt = Field(default=8000, ge=1, le=65535, description='Port the HTTP transports listen on. The `--port` option overrides it.')
    local_files: StrictBool = Field(
        default_factory=lambda data: data.get('transport', 'stdio') == 'stdio',
        alias='local-files',
        description='Allow tools to open server-local files by path. Defaults to true for stdio and false otherwise.',
    )
    # Limits are `None` when there is no limit, which is written as `-1` or `null` in configuration files.
    max_cat_size: int | None = Field(default=MAX_CAT_SIZE, alias='max-cat-size', description=(
        'Largest number of bytes of file data that a tool returns in one call, including `rom_fs_cat`, `container_cat`, and '
        f'tools that return files as Base64 data. {_SIZE_DESCRIPTION}, or `-1` or `null` for no limit.'
    ))
    max_submission_size: int | None = Field(default=MAX_SUBMISSION_SIZE, alias='max-submission-size', description=(
        f'Largest size of a file submitted to a tool, after Base64 decoding. {_SIZE_DESCRIPTION}, or `-1` or `null` for no limit.'
    ))
    submission_cache: SubmissionCacheConfig = Field(default=SubmissionCacheConfig(), alias='submission-cache', description=(
        'Disk cache of the files submitted to tools, which keeps them for later calls with the same file.'
    ))

    @field_validator('max_cat_size', 'max_submission_size', mode='before')
    @classmethod
    def _check_size_limit(cls: type[MCPConfig], value: object) -> int | None:
        return _parse_size_limit(value)


class CliConfig(_Model):
    '''Configuration specific to the `frit.frontend.cli` frontend.'''

    autopatch: StrictBool = Field(default=True, description=(
        'Whether ROMs are automatically softpatched with the patches found next to them. Only `true` or `false` is '
        'accepted. The `--autopatch` and `--no-autopatch` options override it.'
    ))
    units: SizeUnit = Field(default='iec', description=(
        'Units for sizes in human output. Use `iec` (the default) or `iso` to choose units automatically, or '
        '`bytes`, `kiB`, `MiB`, `GiB`, `TiB`, `kB`, `MB`, `GB`, or `TB` to use a fixed unit. '
        'The `--units` option overrides it.'
    ))


class DatCacheConfig(_Model):
    '''Configuration of the caching of DAT files.'''

    model_config = ConfigDict(populate_by_name=True)

    disk_entries: StrictInt = Field(default=DAT_DISK_ENTRIES, alias='disk-entries', ge=0, description=(
        'Largest number of DATs kept in the disk cache, or `0` to not cache DATs on disk.'
    ))
    mem_entries: StrictInt = Field(default=DAT_MEM_ENTRIES, alias='mem-entries', ge=1, description=(
        'Limits memory use while matching: the largest number of chunks of up to 100 entries kept in memory for each '
        'cached DAT, and the largest number of other DATs with their entries loaded at once.'
    ))


type ROMCompression = Literal['auto', 'always', 'never']


type ROMCachePreload = Literal['none', 'reuse', 'full']


class ROMCacheConfig(_Model):
    '''Configuration of the disk cache for the formats, hashes, and metadata of ROMs.'''

    # `None` selects the default, which is written as `-1` or `null` in configuration files.
    preload: ROMCachePreload = Field(
        default='reuse', description='How manage warms the ROM cache for its outputs: none, reuse existing data, or scan in full.',
    )
    max_size: int | None = Field(default=None, alias='max-size', description=(
        f'Size at which old entries are removed from the cache. {_SIZE_DESCRIPTION}, `0` to turn the cache off, or `-1` or '
        '`null` for 1% of the size of the filesystem holding the cache, but at least 256MiB and at most 1GiB.'
    ))
    min_hash_size: int = Field(default=ROM_CACHE_MIN_HASH_SIZE, alias='min-hash-size', description=(
        f'Hashes of data smaller than this are not stored, as they are quick to compute. {_SIZE_DESCRIPTION}, or `0` to '
        'store all hashes.'
    ))
    compression: ROMCompression = Field(default='auto', description=(
        'Whether to compress the metadata of ROMs with Zstd level 1. `auto` compresses metadata larger than 512 bytes if '
        'compression saves at least 1%; `always` and `never` force the encoding on write.'
    ))

    @field_validator('max_size', mode='before')
    @classmethod
    def _check_max_size(cls: type[ROMCacheConfig], value: object) -> int | None:
        return _parse_size_limit(value)

    @field_validator('min_hash_size', mode='before')
    @classmethod
    def _check_min_hash_size(cls: type[ROMCacheConfig], value: object) -> int:
        if value is None or value == -1:
            raise ValueError('min-hash-size must be a nonnegative integer or size string')
        return cast('int', _parse_size_limit(value))


@dataclass(frozen=True, kw_only=True, slots=True)
class ROMCacheSettings:
    '''The effective settings of the ROM cache, see `CacheConfig.rom_settings()`.'''
    max_size: int
    '''The size limit in bytes, or 0 if the cache is turned off.'''
    min_hash_size: int
    compression: ROMCompression
    ignored: tuple[str, ...]
    '''The names of settings of `cache.rom-info` that are set, but have no effect.'''


class ROMInfoCacheConfig(_Model):
    '''The settings of the cache that `cache.rom` has replaced, which are only used as far as they still apply.'''

    disk_entries: StrictInt | None = Field(default=None, ge=0, alias='disk-entries', description=(
        'Replaced by `cache.rom.max-size`. `0` turns the ROM cache off unless `cache.rom.max-size` is set, and other values '
        'are ignored.'
    ))
    compression: ROMCompression | None = Field(default=None, description=(
        'Replaced by `cache.rom.compression`, and only used if that is not set.'
    ))


class CacheConfig(_Model):
    '''Configuration of the caches kept by frit.'''

    path: Path = Field(default_factory=lambda: platformdirs.user_cache_path('frit', None), description=(
        'Directory holding the caches of FRIT, by default the user cache directory of FRIT. Relative paths are relative to '
        'the directory of the configuration file.'
    ))
    dat: DatCacheConfig = Field(default=DatCacheConfig(), description='Caching of parsed DAT files.')
    rom: ROMCacheConfig = Field(default=ROMCacheConfig(), description='Caching of the formats, hashes, and metadata of ROMs.')
    rom_info: ROMInfoCacheConfig = Field(default=ROMInfoCacheConfig(), alias='rom-info', description='Old settings replaced by `rom`.')
    file_check_interval: StrictFloat = Field(
        default=DEFAULT_CHANGE_CHECK_INTERVAL * 1000, ge=0, alias='file-check-interval', description=(
            'Smallest interval, in milliseconds, between checks of whether a file that is kept open in memory has changed '
            'on disk, or `0` to check it every time it is used. Changes made within this time of the last check may not be '
            'noticed until it passes.'
        ),
    )

    @field_validator('path', mode='after')
    @classmethod
    def _resolve_cache_path(cls: type[CacheConfig], value: Path, info: ValidationInfo) -> Path:
        return cast('Path', _resolve_path(value, info))

    @property
    def dat_path(self: Self) -> Path:
        '''The directory of the DAT disk cache.

           The name includes the version of its index, so that versions of
           FRIT that need others can use the same directory `path`.'''
        return self.path / 'dat-v1'

    @property
    def old_dat_path(self: Self) -> Path:
        '''The directory that older versions of FRIT kept the DAT disk cache in.'''
        return self.path / 'dats'

    @property
    def rom_path(self: Self) -> Path:
        '''The SQLite database of the ROM cache.

           The name includes the version of its tables, so that versions of
           FRIT that need others can use the same directory.'''
        return self.path / 'rom' / 'cache-v1.sqlite3'

    @property
    def rom_info_path(self: Self) -> Path:
        '''The SQLite database that older versions of FRIT kept ROM reports in.'''
        return self.path / 'rom-info' / 'cache.sqlite3'

    def rom_settings(self: Self, filesystem_size: int) -> ROMCacheSettings:
        '''Return the effective settings of the ROM cache, given the size of the filesystem holding it.

           The old settings in `rom_info` are applied here. An explicit
           `null` or `-1` for `cache.rom.max-size` counts as set, and `null`
           for an old setting does not.'''
        ignored = []
        size_set = 'max_size' in self.rom.model_fields_set
        max_size = self.rom.max_size

        if max_size is None:
            numerator, denominator = ROM_CACHE_SIZE_FRACTION
            low, high = ROM_CACHE_SIZE_RANGE
            max_size = max(low, min(filesystem_size * numerator // denominator, high))

        if self.rom_info.disk_entries is not None:
            if self.rom_info.disk_entries == 0 and not size_set:
                max_size = 0
            else:
                ignored.append('cache.rom-info.disk-entries')

        compression = self.rom.compression

        if self.rom_info.compression is not None:
            if 'compression' in self.rom.model_fields_set:
                ignored.append('cache.rom-info.compression')
            else:
                compression = self.rom_info.compression

        return ROMCacheSettings(
            max_size=max_size, min_hash_size=self.rom.min_hash_size, compression=compression, ignored=tuple(ignored),
        )

    @property
    def file_check_seconds(self: Self) -> float:
        '''`file_check_interval` in seconds, as passed to `frit.core.file.set_change_check_interval()`.'''
        return self.file_check_interval / 1000


class TempFilesConfig(_Model):
    '''Configuration of the compressed temporary files that FRIT stores intermediate data in.'''

    model_config = ConfigDict(populate_by_name=True)

    compression_level: StrictInt = Field(default=DEFAULT_COMPRESSION_LEVEL, alias='compression-level', description=(
        'zstd compression level of the data that temporary files store on disk. Higher levels use less disk space and more '
        'CPU time, negative levels are faster still, and `0` selects the default level of zstd.'
    ))
    max_memory_size: int = Field(default=DEFAULT_MAX_MEMORY_SIZE, alias='max-memory-size', description=(
        f'Largest size of a temporary file kept in memory before it spills over to disk. {_SIZE_DESCRIPTION}, or `0` to '
        'store every temporary file on disk.'
    ))

    @field_validator('compression_level', mode='after')
    @classmethod
    def _check_compression_level(cls: type[TempFilesConfig], value: int) -> int:
        from compression.zstd import CompressionParameter

        low, high = CompressionParameter.compression_level.bounds()

        if not low <= value <= high:
            raise ValueError(f'compression-level must be from {low} to {high}')
        return value

    @field_validator('max_memory_size', mode='before')
    @classmethod
    def _check_max_memory_size(cls: type[TempFilesConfig], value: object) -> int:
        if value is None or value == -1:
            raise ValueError('max-memory-size must be a nonnegative integer or size string')
        return cast('int', _parse_size_limit(value))


class SQLiteConfig(_Model):
    '''Journaling options for SQLite databases created by FRIT.'''

    journal_mode: JournalMode | None = Field(default=None, description=(
        'SQLite journal mode for all databases, one of `DELETE`, `TRUNCATE`, `PERSIST`, `MEMORY`, or `WAL`, or `null` to '
        'use the default of each database, which is `WAL` for the ROM cache, and `TRUNCATE` on Windows and `DELETE` '
        'elsewhere for all others. `WAL` may improve performance and requires filesystem support. Defaults to `null`.'
    ))
    journal_size_limit: StrictInt = Field(default=DEFAULT_JOURNAL_SIZE_LIMIT, ge=-1, le=(1 << 63) - 1, description=(
        'Size in bytes to which SQLite trims a retained rollback journal or WAL file when it resets it. '
        'Use `-1` for no limit or `0` to truncate the file to zero bytes. Defaults to `0`.'
    ))


class Config(_Model):
    '''Top-level frit configuration.'''

    version: Literal[1] = Field(description=f'Configuration schema version, which must be `{CONFIG_VERSION}`.')
    concurrency: ConcurrencyConfig = Field(default=ConcurrencyConfig(), description=(
        'Limits on the threads and processes used to process data in parallel.'
    ))
    dats: Path | None = Field(default=None, description=(
        'DAT file or directory of DAT files to match against when none is given, or `null` for none. Relative paths are '
        'relative to the directory of the configuration file.'
    ))
    logging: LoggingConfig = Field(default=LoggingConfig(), description='Where log messages are written, and which are shown.')
    exclude_formats: ExcludeFormatsConfig = Field(default=ExcludeFormatsConfig(), alias='exclude-formats', description=(
        'Formats that are never used, by kind of format.'
    ))
    limits: LimitsConfig = Field(default=LimitsConfig(), description='Limits on the resources used by FRIT.')
    hashes: tuple[str, ...] = Field(default=DEFAULT_HASHES, description=(
        f'List of the hashes that ROM information reports, from {", ".join(f"`{x}`" for x in HASH_SELECTORS)}, matched '
        f'ignoring case. Defaults to {", ".join(f"`{x}`" for x in DEFAULT_HASHES)}. Standard digests that are left out are not '
        'reported, while a left out RetroAchievements hash (`ra_hash`), libretro identifier (`lr_crc`), or derived libretro '
        f'identifier (`libretro_derived_id`) is reported as `Skipped`. {", ".join(f"`{x}`" for x in OPTIONAL_HASHES)} are an error '
        'unless the frit-core extra that provides them is installed. The default for the `hashes` option of the CLI '
        '`rom info` command and of the MCP `rom_info` and `rom_report` tools.'
    ))
    raw_fallback: StrictBool = Field(default=True, alias='raw-fallback', description=(
        'Whether rom info, dat match, and dat report use the unrecognized file fallback.'
    ))
    verify_container_hashes: StrictBool = Field(default=False, alias='verify-container-hashes', description=(
        'Whether digests that a container records for a ROM or its component files, such as the CRC32 of a ZIP or 7-Zip '
        'member, are verified '
        'by computing them from the data. When `false`, they are used as the digests of the ROM without reading it, and '
        'their container checksums are reported as unverified.'
    ))
    mcp: MCPConfig = Field(default=MCPConfig(), description='Options that only apply to the MCP server.')
    cli: CliConfig = Field(default=CliConfig(), description='Options that only apply to the command-line interface.')
    cache: CacheConfig = Field(default_factory=CacheConfig, description='Location and limits of the caches of FRIT.')
    sqlite: SQLiteConfig = Field(default=SQLiteConfig(), description='Journaling options for SQLite databases created by FRIT.')
    temp_files: TempFilesConfig = Field(default=TempFilesConfig(), alias='temp-files', description=(
        'Compression and memory use of the temporary files holding intermediate data.'
    ))
    state_dir: Path = Field(default_factory=lambda: platformdirs.user_state_path('frit', None), alias='state-dir', description=(
        'Directory holding the databases that FRIT manages, by default the user state directory of FRIT. It is the default '
        '`state_dir` of every database plugin. Relative paths are relative to the directory of the configuration file.'
    ))
    # `null` settings are normalized to `false` by `_check_plugins()`.
    plugins: frozendict[str, PluginModuleSettings] = Field(default=frozendict(), description=(
        'Plugin modules to load and the settings of their plugins, keyed by module name. Installed plugin modules are '
        'loaded unless they are set to `false` here.'
    ))
    _base_dir: Path | None = PrivateAttr(default=None)

    @model_validator(mode='after')
    def _record_base_dir(self: Self, info: ValidationInfo) -> Self:
        base_dir = info.context.get(BASE_DIR_KEY) if isinstance(info.context, dict) else None
        self._base_dir = None if base_dir is None else Path(base_dir)
        return self

    def __eq__(self: Self, other: object) -> bool:
        # Configurations with the same options are equal wherever they were loaded from.
        if not isinstance(other, BaseModel):
            return NotImplemented

        return type(self) is type(other) and self.__dict__ == other.__dict__

    @property
    def base_dir(self: Self) -> Path | None:
        '''Directory of the configuration file, which relative paths in plugin options resolve against, or None.'''
        return self._base_dir

    @model_validator(mode='before')
    @classmethod
    def _check_removed(cls: type[Config], data: object) -> object:
        if isinstance(data, dict) and (removed := data.keys() & _REMOVED_SECTIONS):
            for key in sorted(removed):
                _LOGGER.warning(f'The `{key}` section has been removed. To migrate, {_REMOVED_SECTIONS[key]}')
            return {key: value for key, value in data.items() if key not in removed}
        return data

    @field_validator('plugins', mode='after')
    @classmethod
    def _check_plugins(cls: type[Config], value: frozendict[str, PluginModuleSettings]) -> frozendict[str, PluginModuleSettings]:
        if invalid := [x for x in value if _MODULE_NAME_RE.fullmatch(x) is None]:
            raise ValueError(f'Invalid plugin module names: {", ".join(invalid)}')

        # `null` is stored as `false`, which has the same meaning, so that dumps that leave out `None` values keep it.
        return frozendict({
            module: False if settings is None else settings if isinstance(settings, bool) else frozendict({
                pid: False if plugin is None else plugin for pid, plugin in settings.items()
            })
            for module, settings in value.items()
        })

    @field_validator('hashes', mode='after')
    @classmethod
    def _check_hashes(cls: type[Config], value: tuple[str, ...]) -> tuple[str, ...]:
        return normalize_hash_names(value)

    @field_validator('state_dir', mode='after')
    @classmethod
    def _resolve_state_dir(cls: type[Config], value: Path, info: ValidationInfo) -> Path:
        return cast('Path', _resolve_path(value, info))

    @field_validator('dats', mode='after')
    @classmethod
    def _resolve_dats(cls: type[Config], value: Path | None, info: ValidationInfo) -> Path | None:
        return _resolve_path(value, info)

    @field_validator('version', mode='before')
    @classmethod
    def _check_version_type(cls: type[Config], value: object) -> object:
        # Lax validation would otherwise accept values such as `true` and `1.0`.
        if type(value) is not int:
            raise ValueError('version must be an integer')
        return value
