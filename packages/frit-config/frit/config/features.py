# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Feature availability for the active frontend configuration.'''

from typing import TYPE_CHECKING, Literal, TypedDict
lazy from os import R_OK, X_OK, access

lazy from frit.core.dat import REMOTE_AVAILABLE
lazy from frit.core.features import native_features
lazy from frit.core.plugin import PluginState, active_plugin_manager
lazy from frit.core.rom.hash import available_hashes

lazy from .plugins import configured_plugin_settings, plugin_status, requirement_status

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.features import NativeFeature

    from .model import Config


class _DatFeatures(TypedDict):
    default_source_configured: bool
    default_source_available: bool
    remote_supported: bool


class _PluginRequirement(TypedDict):
    description: str
    status: Literal['specified', 'unspecified']
    specified: bool


class _PluginFeatures(TypedDict):
    name: str
    status: Literal['enabled', 'disabled']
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
    source = config.dats
    return {
        'default_source_configured': source is not None,
        'default_source_available': source is not None and (_readable_file(source) or (source.is_dir() and access(source, R_OK | X_OK))),
        'remote_supported': REMOTE_AVAILABLE,
    }


def feature_report(config: Config) -> FeatureReport:
    '''Report optional features, DAT source and remote access status, supported hashes, and declared plugin configuration requirements.

       The supported hashes are the names that select hashes for ROM
       information whose optional dependencies are installed, as returned
       by frit.core.rom.hash.available_hashes().
       Plugin options are marked as supplied when passed explicitly, including when they are null.
    '''
    dat = _dat_features(config)
    plugins: dict[str, dict[str, _PluginFeatures]] = {}

    for plugin in active_plugin_manager().plugins():
        if plugin.config_requirements and plugin.state not in (PluginState.REMOVED, PluginState.SHUT_DOWN):
            plugins.setdefault(plugin.module, {})[plugin.plugin_id] = {
                'name': plugin.name,
                'status': plugin_status(configured_plugin_settings(config, plugin.module, plugin.plugin_id)),
                'state': plugin.state.value,
                'config_requirements': {
                    option: {
                        'description': requirement.description,
                        'status': requirement_status(requirement.specified),
                        'specified': requirement.specified,
                    }
                    for option, requirement in plugin.config_requirements.items()
                },
            }

    return {'native': native_features(), 'dat': dat, 'hashes': available_hashes(), 'plugins': plugins}
