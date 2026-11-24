# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration handling for frit frontends.

This package parses and validates configuration for `frit.frontend.cli` and future frontends. It depends only on `frit.core`,
which it uses to load plugins, and `frit.core` and the `frit.native` packages remain usable without it.

The configuration is described by the Pydantic models in `frit.config.model`, configuration files are located and
loaded by the functions in `frit.config.loader`, and the plugin modules selected by a configuration are loaded by
`frit.config.plugins`. The public names from all three are re-exported here.
'''

from typing import TYPE_CHECKING, Literal

lazy from .loader import CONFIG_FILE_NAMES, ConfigError, config_dir, find_config_file, load_config, load_config_file
lazy from .model import (
    CacheConfig,
    CliConfig,
    ConcurrencyConfig,
    Config,
    DatCacheConfig,
    ExcludeFormatsConfig,
    LimitsConfig,
    LoggingConfig,
    LogLevel,
    MCPConfig,
    PatchLimitsConfig,
    PluginModuleSettings,
    PluginSettings,
    RetroAchievementsConfig,
    SubmissionCacheConfig,
)
lazy from .plugins import load_plugin_modules, reload_plugin_modules

if TYPE_CHECKING:
    from typing import Final

type SizeUnit = Literal['iec', 'iso', 'bytes', 'kiB', 'MiB', 'GiB', 'TiB', 'kB', 'MB', 'GB', 'TB']

__all__: Final = (
    'CONFIG_FILE_NAMES',
    'CacheConfig',
    'CliConfig',
    'ConcurrencyConfig',
    'Config',
    'ConfigError',
    'DatCacheConfig',
    'ExcludeFormatsConfig',
    'LimitsConfig',
    'LogLevel',
    'LoggingConfig',
    'MCPConfig',
    'PatchLimitsConfig',
    'PluginModuleSettings',
    'PluginSettings',
    'RetroAchievementsConfig',
    'SizeUnit',
    'SubmissionCacheConfig',
    'config_dir',
    'find_config_file',
    'load_config',
    'load_config_file',
    'load_plugin_modules',
    'reload_plugin_modules',
)
