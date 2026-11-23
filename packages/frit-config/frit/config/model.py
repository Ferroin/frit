# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Pydantic models describing the structure of frit configuration files.

Pydantic models do not use `__slots__`, as Pydantic stores field values in the instance `__dict__`.
'''

import re

from typing import TYPE_CHECKING, Any, Literal, cast
lazy import os
lazy import sys

lazy from decimal import Decimal
lazy from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, ValidationInfo, field_validator
lazy import platformdirs

from frit.core.file.patch import DEFAULT_LIMITS, PatchLimits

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

#: Default source URL for downloading libretro database files, matching RetroArch.
LIBRETRO_DB_SOURCE: Final = 'https://buildbot.libretro.com/assets/frontend/database-rdb.zip'

#: Key in the Pydantic validation context holding the directory that relative paths are resolved against.
BASE_DIR_KEY: Final = 'base_dir'


class _Model(BaseModel):
    '''Base class for configuration models, which are immutable and reject unknown keys.'''

    model_config = ConfigDict(extra='forbid', frozen=True, serialize_by_alias=True)


def _resolve_path(value: Path | None, info: ValidationInfo) -> Path | None:
    '''Resolve a relative path against `BASE_DIR_KEY` in the validation context when both are present.'''
    base_dir = info.context.get(BASE_DIR_KEY) if isinstance(info.context, dict) else None
    if value is None or base_dir is None:
        return value
    return Path(base_dir) / value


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

    #: ROM format IDs to exclude, corresponding to the `--exclude-rom-formats` CLI option.
    rom: tuple[str, ...] = ()
    #: Patch format IDs to exclude, corresponding to the `--exclude-patch-formats` CLI option.
    patch: tuple[str, ...] = ()
    #: Container format IDs to exclude, corresponding to the `--exclude-container-formats` CLI option.
    container: tuple[str, ...] = ()
    #: DAT format IDs to exclude, corresponding to the `--exclude-dat-formats` CLI option.
    dat: tuple[str, ...] = ()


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

    model_config = ConfigDict(extra='forbid', frozen=True, populate_by_name=True, serialize_by_alias=True)

    #: Maximum allowed patch file size in bytes, or `None` (`-1` in config) for no limit.
    max_patch_size: int | None = Field(default=DEFAULT_LIMITS.max_patch_size, alias='max-patch-size')
    #: Maximum allowed decoded payload size in bytes, or `None` (`-1` in config) for no limit.
    max_decoded_size: int | None = Field(default=DEFAULT_LIMITS.max_decoded_size, alias='max-decoded-size')
    #: Maximum allowed output file size in bytes, or `None` (`-1` in config) for no limit.
    max_output_size: int | None = Field(default=DEFAULT_LIMITS.max_output_size, alias='max-output-size')
    #: Maximum allowed ROM normalization input size in bytes, or `None` (`-1` in config) for no limit.
    max_normalization_size: int | None = Field(default=DEFAULT_LIMITS.max_normalization_size, alias='max-normalization-size')
    #: Maximum allowed record/entry/window count, or `None` (`-1` in config) for no limit.
    max_records: int | None = Field(default=DEFAULT_LIMITS.max_records, alias='max-records')
    #: Maximum allowed metadata field size in bytes, or `None` (`-1` in config) for no limit.
    max_metadata_size: int | None = Field(default=DEFAULT_LIMITS.max_metadata_size, alias='max-metadata-size')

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

    #: Largest number of threads used for parallel read operations, such as decompressing CHD hunks, counting the thread
    #: that started them, or `-1` for the default. `0` and `1` both keep the work on the thread that started it.
    readers: StrictInt = Field(default=-1, ge=-1)
    #: Largest number of worker processes used to process requests and files in parallel, or `-1` for the default. `0`
    #: processes them in the requesting process instead of in worker processes.
    workers: StrictInt = Field(default=-1, ge=-1)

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

    patch: PatchLimitsConfig = PatchLimitsConfig()


class SubmissionCacheConfig(_Model):
    '''Configuration of the disk cache of files submitted to the MCP server.'''

    model_config = ConfigDict(extra='forbid', frozen=True, populate_by_name=True, serialize_by_alias=True)

    #: Directory holding the cache, or `None` for the `mcp-submission` subdirectory of `cache.path`.
    #: Relative paths are resolved against the directory containing the configuration file.
    path: Path | None = None
    #: Largest number of submitted files kept, or `None` (`-1` in config) for the default, which is twice the number of
    #: worker processes, counting in-process work as one. Written as `max-entries` in configuration files.
    entries: StrictInt | None = Field(default=None, alias='max-entries', ge=-1)
    #: Largest total size of the submitted files kept in bytes, or `None` (`-1` in config) for the default, which is 10% of
    #: the size of the filesystem holding the cache, but at most 64 GiB. Written as `max-disk-usage` in configuration files.
    disk_usage: int | None = Field(default=None, alias='max-disk-usage')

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

    model_config = ConfigDict(extra='forbid', frozen=True, populate_by_name=True, serialize_by_alias=True)

    #: Tools to disable, by name. Written as `disabled-tools` in configuration files.
    disabled_tools: tuple[str, ...] = Field(default=(), alias='disabled-tools')
    #: Default transport: 'stdio' or 'http'.
    transport: Literal['stdio', 'http'] = 'stdio'
    #: Host for HTTP transport.
    host: str = '127.0.0.1'
    #: Port for HTTP transport.
    port: int = 8000
    #: Maximum number of bytes `rom_fs_cat` returns in one call, or `None` (`-1` in config) for no limit.
    #: Written as `max-cat-size` in configuration files.
    max_cat_size: int | None = Field(default=MAX_CAT_SIZE, alias='max-cat-size')
    #: Maximum size in bytes of a file submitted to a tool, or `None` (`-1` in config) for no limit.
    #: Written as `max-submission-size` in configuration files.
    max_submission_size: int | None = Field(default=MAX_SUBMISSION_SIZE, alias='max-submission-size')
    #: Configuration of the disk cache of submitted files. Written as `submission-cache` in configuration files.
    submission_cache: SubmissionCacheConfig = Field(default=SubmissionCacheConfig(), alias='submission-cache')

    @field_validator('max_cat_size', 'max_submission_size', mode='before')
    @classmethod
    def _check_size_limit(cls: type[MCPConfig], value: object) -> int | None:
        return _parse_size_limit(value)


class CliConfig(_Model):
    '''Configuration specific to the `frit.frontend.cli` frontend.'''

    #: Whether to automatically softpatch ROMs with discovered patches by default, corresponding to the
    #: `--autopatch/--no-autopatch` CLI options. Only boolean values are accepted.
    autopatch: StrictBool = True


class RetroAchievementsConfig(_Model):
    '''RetroAchievements API credentials, offline database storage, and snapshot request limits.'''

    #: Web API key used for remote lookup and offline dumping, unless overridden by the frontend.
    api_key: str | None = Field(default=None, alias='api-key', repr=False)
    #: Local snapshot root; relative configured paths resolve against the configuration file.
    local_db: Path = Field(default_factory=lambda: platformdirs.user_state_path('frit', None) / 'ra_db', alias='local-db')
    #: Maximum outstanding requests for an offline dump.
    max_outstanding_requests: StrictInt = Field(default=4, ge=1, alias='max-outstanding-requests')
    #: Maximum request starts per second for an offline dump.
    requests_per_second: StrictFloat = Field(default=64.0, gt=0, le=64, alias='requests-per-second')

    @field_validator('local_db', mode='after')
    @classmethod
    def _resolve_local_db(cls: type[RetroAchievementsConfig], value: Path, info: ValidationInfo) -> Path:
        base_dir = info.context.get(BASE_DIR_KEY) if isinstance(info.context, dict) else None
        return value if base_dir is None else Path(base_dir) / value


def _retroarch_db_candidates() -> tuple[Path, ...]:
    '''Return candidate RetroArch libretro database directories for the current platform.'''
    if sys.platform == 'win32':
        return (
            platformdirs.user_config_path('RetroArch', None, roaming=True) / 'database' / 'rdb',
            Path('C:/RetroArch-Win64/database/rdb'),
        )
    if sys.platform == 'darwin':
        return (
            Path.home() / 'Library' / 'Application Support' / 'RetroArch' / 'database' / 'rdb',
        )
    return (
        platformdirs.user_config_path('retroarch', None) / 'database' / 'rdb',
        Path.home() / '.var' / 'app' / 'org.libretro.RetroArch' / 'config' / 'retroarch' / 'database' / 'rdb',
    )


def _default_libretro_db() -> Path:
    '''Return the first existing RetroArch database directory, or `lr_db` under the user state directory.'''
    for candidate in _retroarch_db_candidates():
        if candidate.is_dir():
            return candidate
    return platformdirs.user_state_path('frit', None) / 'lr_db'


class LibretroConfig(_Model):
    '''Libretro database location and download source.'''

    model_config = ConfigDict(extra='forbid', frozen=True, populate_by_name=True, serialize_by_alias=True)

    #: Local libretro database directory; relative configured paths resolve against the configuration file.
    local_db: Path = Field(default_factory=_default_libretro_db, alias='local-db')
    #: Source URL for downloading libretro database files.
    db_source: str = Field(default=LIBRETRO_DB_SOURCE, alias='db-source')

    @field_validator('local_db', mode='after')
    @classmethod
    def _resolve_local_db(cls: type[LibretroConfig], value: Path, info: ValidationInfo) -> Path:
        return cast('Path', _resolve_path(value, info))


class DatCacheConfig(_Model):
    '''Configuration of the caching of DAT files.'''

    model_config = ConfigDict(extra='forbid', frozen=True, populate_by_name=True, serialize_by_alias=True)

    #: Largest number of DAT files kept in the disk cache. Written as `disk-entries` in configuration files.
    disk_entries: StrictInt = Field(default=DAT_DISK_ENTRIES, alias='disk-entries', ge=0)
    #: Largest number of loaded chunks of entries kept in memory for each DAT in the frit DAT cache format, including DATs
    #: loaded from the disk cache, and largest number of other DATs with their entries loaded at once.
    #: Written as `mem-entries` in configuration files.
    mem_entries: StrictInt = Field(default=DAT_MEM_ENTRIES, alias='mem-entries', ge=1)


class CacheConfig(_Model):
    '''Configuration of the caches kept by frit.'''

    #: Directory holding the caches, defaulting to the platformdirs user cache directory.
    #: Relative paths are resolved against the directory containing the configuration file.
    path: Path = Field(default_factory=lambda: platformdirs.user_cache_path('frit', None))
    dat: DatCacheConfig = DatCacheConfig()

    @field_validator('path', mode='after')
    @classmethod
    def _resolve_cache_path(cls: type[CacheConfig], value: Path, info: ValidationInfo) -> Path:
        return cast('Path', _resolve_path(value, info))

    @property
    def dat_path(self: Self) -> Path:
        '''The directory of the DAT disk cache, which is the `dats` subdirectory of `path`.'''
        return self.path / 'dats'


class Config(_Model):
    '''Top-level frit configuration.'''

    version: Literal[0]
    concurrency: ConcurrencyConfig = ConcurrencyConfig()
    #: Default location to load DAT files from, or `None` if unset.
    #: Relative paths are resolved against the directory containing the configuration file.
    dats: Path | None = None
    logging: LoggingConfig = LoggingConfig()
    exclude_formats: ExcludeFormatsConfig = Field(default=ExcludeFormatsConfig(), alias='exclude-formats')
    limits: LimitsConfig = LimitsConfig()
    mcp: MCPConfig | None = None
    cli: CliConfig = CliConfig()
    libretro: LibretroConfig = Field(default_factory=LibretroConfig)
    retroachievements: RetroAchievementsConfig = Field(default_factory=RetroAchievementsConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    #: Plugin modules to load, as a mapping of absolute module names to `PluginModuleSettings`. Modules advertised by
    #: installed distributions are also loaded unless they are disabled here. `null` values are normalized to `false`.
    plugins: frozendict[str, PluginModuleSettings] = frozendict()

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

    @field_validator('dats', mode='after')
    @classmethod
    def _resolve_dats(cls: type[Config], value: Path | None, info: ValidationInfo) -> Path | None:
        return _resolve_path(value, info)

    @field_validator('version', mode='before')
    @classmethod
    def _check_version_type(cls: type[Config], value: object) -> object:
        # Lax validation would otherwise accept values such as `false` and `0.0` as version 0.
        if type(value) is not int:
            raise ValueError('version must be an integer')
        return value
