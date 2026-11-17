# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.plugin.'''

from typing import TYPE_CHECKING, Final, Self, cast

lazy import sys

lazy from types import ModuleType

import pytest

from frit.core.plugin import (FritPlugin, PluginUnavailable, load_container_plugins, load_dat_plugins,
                              load_patch_plugins, load_plugin_module, load_rom_plugins)

lazy import frit.core.plugin as plugin_module

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping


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


class _KindPlugin(FritPlugin, name='Kind Plugin'):
    '''Plugin that reports providing a single kind of format and records whether it was loaded.'''
    __slots__ = ('kind', 'loaded')

    def __init__(self: Self, *, kind: str) -> None:
        super().__init__(kind=kind)
        self.kind = kind
        self.loaded = False

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        return self.kind == 'rom'

    @property
    def plugin_provides_patch_formats(self: Self) -> bool:
        return self.kind == 'patch'

    @property
    def plugin_provides_container_formats(self: Self) -> bool:
        return self.kind == 'container'

    @property
    def plugin_provides_dat_formats(self: Self) -> bool:
        return self.kind == 'dat'

    def plugin_load(self: Self) -> bool:
        self.loaded = True
        return True


_LOADERS: Final = frozendict(
    rom=load_rom_plugins,
    patch=load_patch_plugins,
    container=load_container_plugins,
    dat=load_dat_plugins,
)


@pytest.mark.parametrize('kind', tuple(_LOADERS))
def test_load_plugins_by_kind(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    '''Each loader MUST load every unloaded plugin of its kind, and only those plugins.'''
    pids = tuple(f'{k}{i}' for k in _LOADERS for i in range(2))
    _install_module(monkeypatch, '_frit_test_plugins', {pid: _KindPlugin for pid in pids})

    load_plugin_module('_frit_test_plugins', config={pid: {'kind': pid[:-1]} for pid in pids})
    plugins = {pid: plugin_module._UNLOADED_PLUGINS[('_frit_test_plugins', pid)] for pid in pids}

    _LOADERS[kind]()

    expected = {pid for pid in pids if pid.startswith(kind)}
    assert {ident[1] for ident in plugin_module._LOADED_PLUGINS} == expected
    assert {ident[1] for ident in plugin_module._UNLOADED_PLUGINS} == set(pids) - expected
    assert {pid for pid, plugin in plugins.items() if cast(_KindPlugin, plugin).loaded} == expected


def test_load_plugin_module_options(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Configuration MUST be passed to plugins, excluded plugins MUST be skipped, and neither argument may be mutated.'''
    _install_module(monkeypatch, '_frit_test_plugins', {'rom': _KindPlugin, 'good': _GoodPlugin})
    config = frozendict(rom=frozendict(kind='rom'))
    exclude = ('good',)

    load_plugin_module('_frit_test_plugins', config=config, exclude=exclude)

    assert set(plugin_module._UNLOADED_PLUGINS) == {('_frit_test_plugins', 'rom')}
    assert cast(_KindPlugin, plugin_module._UNLOADED_PLUGINS[('_frit_test_plugins', 'rom')]).kind == 'rom'
    assert config == frozendict(rom=frozendict(kind='rom'))
    assert exclude == ('good',)
