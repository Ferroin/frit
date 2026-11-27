# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Feature availability for the active frontend configuration.'''

from typing import TYPE_CHECKING, TypedDict
lazy from os import R_OK, X_OK, access

from frit.core.types.exceptions import FRITException
lazy from frit.core.dat import REMOTE_AVAILABLE
lazy from frit.core.dat.plugin import database_plugins
lazy from frit.core.features import native_features
lazy from frit.core.plugin import PluginState, active_plugin_manager
lazy from frit.core.rom.hash import available_hashes

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Any

    from frit.core.dat.plugin import DatabasePlugin
    from frit.core.features import NativeFeature

    from .model import Config


class _DatFeatures(TypedDict):
    default_source_configured: bool
    default_source_available: bool
    libretro_local: bool
    remote_supported: bool
    retroachievements_local: bool
    retroachievements_web_api: bool


class _PluginRequirement(TypedDict):
    description: str
    specified: bool


class _PluginFeatures(TypedDict):
    name: str
    state: str
    config_requirements: dict[str, _PluginRequirement]


class FeatureReport(TypedDict):
    '''Native, DAT, and plugin feature status and supported hashes without configuration values.'''

    native: dict[str, NativeFeature]
    dat: _DatFeatures
    hashes: tuple[str, ...]
    plugins: dict[str, dict[str, _PluginFeatures]]


def _readable_file(path: Path) -> bool:
    return path.is_file() and access(path, R_OK)


def _fetched(databases: Mapping[str, DatabasePlugin[Any]], db_id: str) -> bool:
    plugin = databases.get(db_id)

    try:
        return plugin is not None and plugin.fetched
    except (FRITException, OSError):
        return False


def _dat_features(config: Config) -> _DatFeatures:
    source = config.dats
    databases = database_plugins()
    ra = databases.get('retroachievements')
    return {
        'default_source_configured': source is not None,
        'default_source_available': source is not None and (_readable_file(source) or (source.is_dir() and access(source, R_OK | X_OK))),
        'libretro_local': _fetched(databases, 'libretro'),
        'remote_supported': REMOTE_AVAILABLE,
        'retroachievements_local': _fetched(databases, 'retroachievements'),
        'retroachievements_web_api': ra is not None and bool(getattr(ra.config, 'api_key', None)),
    }


def feature_report(config: Config) -> FeatureReport:
    '''Report optional features, local database file presence, supported hashes, and declared plugin configuration requirements.

       The supported hashes are the names that select hashes for ROM
       information whose optional dependencies are installed, as returned
       by frit.core.rom.hash.available_hashes().
       Web API status indicates whether the active configuration supplies an API key.
       Plugin options are marked as supplied when passed explicitly, including when they are null.
    '''
    dat = _dat_features(config)
    plugins: dict[str, dict[str, _PluginFeatures]] = {}

    for plugin in active_plugin_manager().plugins():
        if plugin.config_requirements and plugin.state not in (PluginState.REMOVED, PluginState.SHUT_DOWN):
            plugins.setdefault(plugin.module, {})[plugin.plugin_id] = {
                'name': plugin.name,
                'state': plugin.state.value,
                'config_requirements': {
                    option: {'description': requirement.description, 'specified': requirement.specified}
                    for option, requirement in plugin.config_requirements.items()
                },
            }

    return {'native': native_features(), 'dat': dat, 'hashes': available_hashes(), 'plugins': plugins}
