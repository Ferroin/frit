# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Feature availability for the active frontend configuration.'''

from typing import TYPE_CHECKING, NotRequired, TypedDict
lazy import importlib.util

lazy from os import R_OK, X_OK, access

lazy from frit.core.features import native_features
lazy from frit.core.plugin import PluginState, active_plugin_manager
lazy from frit.core.rom.hash import available_hashes

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.features import NativeFeature

    from .model import Config


class _DatFeatures(TypedDict):
    available: bool
    default_source_configured: NotRequired[bool]
    default_source_available: NotRequired[bool]
    libretro_local: NotRequired[bool]
    libretro_rdb_supported: NotRequired[bool]
    retroachievements_local: NotRequired[bool]
    retroachievements_web_api: NotRequired[bool]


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


def _dat_features(config: Config) -> _DatFeatures:
    if importlib.util.find_spec('frit.dat') is None:
        return {'available': False}

    from frit.dat.formats import LIBRETRO_RDB_AVAILABLE

    source = config.dats
    return {
        'available': True,
        'default_source_configured': source is not None,
        'default_source_available': source is not None and (_readable_file(source) or (source.is_dir() and access(source, R_OK | X_OK))),
        'libretro_local': any(map(_readable_file, config.libretro.local_db.rglob('*.rdb', case_sensitive=False))),
        'libretro_rdb_supported': LIBRETRO_RDB_AVAILABLE,
        'retroachievements_local': any(
            index.parent.name.isdecimal() and _readable_file(index)
            for index in config.retroachievements.local_db.glob('*/index.json')
        ),
        'retroachievements_web_api': bool(config.retroachievements.api_key),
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
