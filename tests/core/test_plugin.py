# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.plugin.'''

import sys

from collections.abc import Iterator, Mapping
from types import ModuleType
from typing import Self

import pytest

import frit.core.plugin as plugin_module

from frit.core.plugin import FritPlugin, PluginUnavailable, load_plugin_module


class _GoodPlugin(FritPlugin, name='Good Plugin'):
    '''Plugin that initializes and loads successfully.'''
    __slots__ = ()

    def plugin_load(self: Self) -> bool:
        return True


class _UnavailablePlugin(FritPlugin, name='Unavailable Plugin'):
    '''Plugin that disables itself during initialization.'''
    __slots__ = ()

    def __init__(self: Self, **kwargs: object) -> None:
        raise PluginUnavailable('not available')

    def plugin_load(self: Self) -> bool:
        return True


class _BrokenPlugin(FritPlugin, name='Broken Plugin'):
    '''Plugin that fails unexpectedly during initialization.'''
    __slots__ = ()

    def __init__(self: Self, **kwargs: object) -> None:
        raise RuntimeError('broken')

    def plugin_load(self: Self) -> bool:
        return True


@pytest.fixture(autouse=True)
def _clean_registries() -> Iterator[None]:
    '''Ensure each test starts and ends with empty plugin registries.'''
    registries = (plugin_module._PLUGIN_MODULES, plugin_module._LOADED_PLUGINS, plugin_module._UNLOADED_PLUGINS)

    for registry in registries:
        registry.clear()

    yield

    for registry in registries:
        registry.clear()


def _install_module(monkeypatch: pytest.MonkeyPatch, modname: str, plugins: Mapping[str, type[FritPlugin]]) -> None:
    '''Install a synthetic plugin module under the given name.'''
    module = ModuleType(modname)
    vars(module).update(
        FRIT_PLUGINS=plugins,
        FRIT_PLUGIN_VERSION='1.0',
        FRIT_PLUGIN_MODULE_NAME='Test Plugins',
    )
    monkeypatch.setitem(sys.modules, modname, module)


@pytest.mark.parametrize('failing', (_UnavailablePlugin, _BrokenPlugin))
def test_failed_init_first_plugin(monkeypatch: pytest.MonkeyPatch, failing: type[FritPlugin]) -> None:
    '''A plugin that fails to initialize as the first in its module MUST be skipped without error.'''
    _install_module(monkeypatch, '_frit_test_plugins', {'failing': failing, 'good': _GoodPlugin})

    load_plugin_module('_frit_test_plugins')

    assert set(plugin_module._UNLOADED_PLUGINS) == {('_frit_test_plugins', 'good')}
    assert isinstance(plugin_module._UNLOADED_PLUGINS[('_frit_test_plugins', 'good')], _GoodPlugin)


@pytest.mark.parametrize('failing', (_UnavailablePlugin, _BrokenPlugin))
def test_failed_init_later_plugin(monkeypatch: pytest.MonkeyPatch, failing: type[FritPlugin]) -> None:
    '''A plugin that fails to initialize MUST NOT be registered using the instance of an earlier plugin.'''
    _install_module(monkeypatch, '_frit_test_plugins', {'good': _GoodPlugin, 'failing': failing})

    load_plugin_module('_frit_test_plugins')

    assert set(plugin_module._UNLOADED_PLUGINS) == {('_frit_test_plugins', 'good')}
