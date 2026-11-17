# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.config.plugins.'''

import logging

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Self

lazy import sys

lazy from types import ModuleType

import pytest

from frit.core.plugin import FritPlugin

lazy import frit.config.plugins as plugins_module

lazy from frit.config import ConfigError
lazy from frit.config.model import Config
lazy from frit.config.plugins import load_plugin_modules
lazy from frit.core.plugin import PLUGIN_API_VERSION, PluginKind, PluginManager

if TYPE_CHECKING:
    from collections.abc import Mapping

_FIRST: Final = '_frit_test_config_plugins_a'
_SECOND: Final = '_frit_test_config_plugins_b'
_DISCOVERED: Final = '_frit_test_config_plugins_c'


@dataclass(kw_only=True, frozen=True, slots=True)
class _Options:
    '''Configuration for _ConfiguredPlugin.'''
    value: int = 0


class _ConfiguredPlugin(FritPlugin[_Options], name='Configured', config=_Options):
    '''Plugin accepting configuration.'''
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pass


class _PlainPlugin(FritPlugin, name='Plain'):
    '''Plugin without configuration.'''
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pass


def _install(monkeypatch: pytest.MonkeyPatch, modname: str, plugins: Mapping[str, type[FritPlugin[Any]]]) -> None:
    '''Install a synthetic plugin module under the given name.'''
    module = ModuleType(modname)
    vars(module).update(
        FRIT_PLUGIN_API_VERSION=PLUGIN_API_VERSION,
        FRIT_PLUGINS=plugins,
        FRIT_PLUGIN_VERSION='1.0',
        FRIT_PLUGIN_MODULE_NAME=modname,
    )
    monkeypatch.setitem(sys.modules, modname, module)


@pytest.fixture
def manager(monkeypatch: pytest.MonkeyPatch) -> PluginManager:
    '''Provide a fresh plugin manager, with no plugin modules advertised by installed distributions.'''
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: ())
    for modname in (_FIRST, _SECOND, _DISCOVERED):
        _install(monkeypatch, modname, {'configured': _ConfiguredPlugin, 'plain': _PlainPlugin})
    return PluginManager()


def _loaded(manager: PluginManager) -> dict[tuple[str, str], object]:
    '''Return the configuration of each initialized plugin, keyed by module and plugin ID.'''
    return {(i.module, i.plugin_id): manager._plugins[(i.module, i.plugin_id)].config for i in manager.plugins()}


def test_plugin_settings(manager: PluginManager) -> None:
    '''Plugins MUST receive mapping settings as configuration, be skipped when set to false or null, and be enabled otherwise.'''
    config = Config.model_validate({'version': 0, 'plugins': {
        _FIRST: {'configured': {'value': 3}, 'plain': True},
        _SECOND: {'configured': None, 'plain': {}},
    }})

    load_plugin_modules(config, manager)

    assert _loaded(manager) == {
        (_FIRST, 'configured'): _Options(value=3),
        (_FIRST, 'plain'): None,
        (_SECOND, 'plain'): None,
    }


@pytest.mark.parametrize('settings', (True, {}), ids=('true', 'empty'))
def test_module_enabled(manager: PluginManager, settings: object) -> None:
    '''A module set to true or an empty mapping MUST have all of its plugins enabled without configuration.'''
    load_plugin_modules(Config.model_validate({'version': 0, 'plugins': {_FIRST: settings}}), manager)

    assert _loaded(manager) == {(_FIRST, 'configured'): _Options(), (_FIRST, 'plain'): None}


@pytest.mark.parametrize('settings', (False, None), ids=('false', 'null'))
def test_module_disabled(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, settings: object) -> None:
    '''A module set to false or null MUST NOT be loaded, even when it is advertised by an installed distribution.'''
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: (_FIRST,))

    load_plugin_modules(Config.model_validate({'version': 0, 'plugins': {_FIRST: settings}}), manager)

    assert manager.modules() == ()


def test_module_order(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Configured modules MUST be loaded in order, followed by advertised modules that are not configured.'''
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: (_DISCOVERED, _FIRST))

    load_plugin_modules(Config.model_validate({'version': 0, 'plugins': {_SECOND: True, _FIRST: {'plain': False}}}), manager)

    assert [i.module for i in manager.modules()] == [_SECOND, _FIRST, _DISCOVERED]
    assert (_FIRST, 'plain') not in _loaded(manager)


@pytest.mark.parametrize('modname', ('_frit_test_missing_module', 'sys'), ids=('missing', 'not-plugin-module'))
def test_configured_module_failure(manager: PluginManager, modname: str) -> None:
    '''A configured module that cannot be loaded MUST raise ConfigError naming it.'''
    with pytest.raises(ConfigError, match=f'Failed to load plugin module {modname}: '):
        load_plugin_modules(Config.model_validate({'version': 0, 'plugins': {modname: True}}), manager)


def test_discovered_module_failure(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''An advertised module that is not configured and cannot be loaded MUST be warned about without stopping other modules.'''
    caplog.set_level(logging.WARNING)
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: ('_frit_test_missing_module', _FIRST))

    load_plugin_modules(Config.model_validate({'version': 0}), manager)

    assert [i.module for i in manager.modules()] == [_FIRST]
    assert [r.getMessage().split(':')[0] for r in caplog.records if r.levelname == 'WARNING'] == [
        'Failed to load advertised plugin module _frit_test_missing_module',
    ]


def test_default_manager(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Modules MUST be loaded into PLUGIN_MANAGER when no manager is given.'''
    monkeypatch.setattr(plugins_module, 'PLUGIN_MANAGER', manager)

    load_plugin_modules(Config.model_validate({'version': 0, 'plugins': {_FIRST: True}}))

    assert [i.module for i in manager.modules()] == [_FIRST]


def test_default_modules_first(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Default modules MUST be loaded first, with their configuration if they are listed, before other modules.'''
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: (_DISCOVERED,))
    manager.add_default_module(_SECOND)

    load_plugin_modules(Config.model_validate({'version': 0, 'plugins': {_FIRST: True, _SECOND: {'configured': {'value': 2}}}}), manager)

    assert [i.module for i in manager.modules()] == [_SECOND, _FIRST, _DISCOVERED]
    assert _loaded(manager)[(_SECOND, 'configured')] == _Options(value=2)


def test_default_module_disabled(manager: PluginManager) -> None:
    '''A default module set to false MUST be disabled, so that it is not loaded when plugins are loaded later.'''
    manager.add_default_module(_FIRST)

    load_plugin_modules(Config.model_validate({'version': 0, 'plugins': {_FIRST: False}}), manager)
    manager.load_plugins(PluginKind.ROM)

    assert manager.modules() == ()


def test_disable_loaded_module(manager: PluginManager) -> None:
    '''Disabling a module that is already loaded MUST raise ConfigError.'''
    manager.load_plugin_module(_FIRST)

    with pytest.raises(ConfigError, match=f'Failed to disable plugin module {_FIRST}: '):
        load_plugin_modules(Config.model_validate({'version': 0, 'plugins': {_FIRST: False}}), manager)


def test_default_module_failure(manager: PluginManager) -> None:
    '''A default module that cannot be loaded MUST raise ConfigError.'''
    manager.add_default_module('_frit_test_missing_module')

    with pytest.raises(ConfigError, match='Failed to load plugin module _frit_test_missing_module: '):
        load_plugin_modules(Config.model_validate({'version': 0}), manager)
