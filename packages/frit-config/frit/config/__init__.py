# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration handling for frit frontends.

This package parses and validates configuration for `frit.cli` and future frontends. It depends only on `frit.core`,
which it uses to validate format IDs, and `frit.core` and the `frit.native` packages remain usable without it.

The configuration is described by the Pydantic models in `frit.config.model`, and configuration files are located and
loaded by the functions in `frit.config.loader`. The public names from both are re-exported here.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.config.loader',
    'frit.config.model',
    'typing',
)

from typing import TYPE_CHECKING

from .loader import CONFIG_FILE_NAMES, ConfigError, config_dir, find_config_file, load_config, load_config_file
from .model import (CliConfig, Config, ExcludeFormatsConfig, KeysConfig, LimitsConfig,
                    LoggingConfig, LogLevel, MCPConfig, PatchLimitsConfig, RetroAchievementsConfig)

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'CONFIG_FILE_NAMES',
    'CliConfig',
    'Config',
    'ConfigError',
    'ExcludeFormatsConfig',
    'KeysConfig',
    'LimitsConfig',
    'LogLevel',
    'LoggingConfig',
    'MCPConfig',
    'PatchLimitsConfig',
    'RetroAchievementsConfig',
    'config_dir',
    'find_config_file',
    'load_config',
    'load_config_file',
)
