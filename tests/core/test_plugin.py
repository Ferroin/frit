# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.plugin.'''

import logging

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Self

lazy import sys

lazy from importlib.metadata import EntryPoint
lazy from types import ModuleType

import pytest

from frit.core.plugin import FormatPlugin, FritPlugin, PluginKind, PluginUnavailable

lazy import frit.core.plugin as export_module

lazy from frit.core.plugin import (PLUGIN_API_VERSION, PLUGIN_MANAGER, PluginException, PluginInfo,
                                   PluginManager, PluginModuleInfo, PluginState, format_plugin)

if TYPE_CHECKING:
    from collections.abc import Mapping

_MODNAME: Final = '_frit_test_plugins'


class _GoodPlugin(FritPlugin, name='Good Plugin'):
    '''Plugin that initializes and loads successfully.'''
    __slots__ = ()

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        return True

    def plugin_load(self: Self) -> None:
        pass


class _UnavailablePlugin(FritPlugin, name='Unavailable Plugin'):
    '''Plugin that disables itself during initialization.'''
    __slots__ = ()

    def __init__(self: Self, config: None) -> None:
        raise PluginUnavailable('not available')

    def plugin_load(self: Self) -> None:
        pass


class _BrokenPlugin(FritPlugin, name='Broken Plugin'):
    '''Plugin that fails unexpectedly during initialization.'''
    __slots__ = ()

    def __init__(self: Self, config: None) -> None:
        raise RuntimeError('broken')

    def plugin_load(self: Self) -> None:
        pass


@dataclass(kw_only=True, frozen=True, slots=True)
class _KindConfig:
    '''Configuration for _KindPlugin.'''
    kinds: tuple[PluginKind, ...]


class _KindPlugin(FritPlugin[_KindConfig], name='Kind Plugin', config=_KindConfig):
    '''Plugin whose provided kinds are configurable and can change at runtime, and which records whether it was loaded.'''
    __slots__ = ('kinds', 'loaded')

    def __init__(self: Self, config: _KindConfig) -> None:
        super().__init__(config)
        self.kinds = config.kinds
        self.loaded = False

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        return PluginKind.ROM in self.kinds

    @property
    def plugin_provides_patch_formats(self: Self) -> bool:
        return PluginKind.PATCH in self.kinds

    @property
    def plugin_provides_container_formats(self: Self) -> bool:
        return PluginKind.CONTAINER in self.kinds

    @property
    def plugin_provides_dat_formats(self: Self) -> bool:
        return PluginKind.DAT in self.kinds

    def plugin_load(self: Self) -> None:
        assert not self.loaded
        self.loaded = True


@pytest.fixture
def manager() -> PluginManager:
    '''Provide a fresh plugin manager.'''
    return PluginManager()


def _install_module(
    monkeypatch: pytest.MonkeyPatch,
    plugins: Mapping[str, type[FritPlugin[Any]]],
    modname: str = _MODNAME,
    api_version: object = None,
) -> None:
    '''Install a synthetic plugin module under the given name, targeting the current plugin API version by default.'''
    module = ModuleType(modname)
    vars(module).update(
        FRIT_PLUGIN_API_VERSION=PLUGIN_API_VERSION if api_version is None else api_version,
        FRIT_PLUGINS=plugins,
        FRIT_PLUGIN_VERSION='1.0',
        FRIT_PLUGIN_MODULE_NAME='Test Plugins',
    )
    monkeypatch.setitem(sys.modules, modname, module)


def _plugin[T: FritPlugin[Any]](manager: PluginManager, pid: str, cls: type[T]) -> T:
    '''Fetch an initialized plugin instance from a manager.'''
    plugin = manager._plugins[(_MODNAME, pid)]
    assert isinstance(plugin, cls)
    return plugin


def _pids(manager: PluginManager, state: PluginState | None = None) -> set[str]:
    '''Return the IDs of initialized plugins, optionally only those in the given state.'''
    return {info.plugin_id for info in manager.plugins() if state is None or info.state is state}


@pytest.mark.parametrize('failing', (_UnavailablePlugin, _BrokenPlugin))
def test_failed_init_first_plugin(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, failing: type[FritPlugin[Any]]) -> None:
    '''A plugin that fails to initialize as the first in its module MUST be skipped without error.'''
    _install_module(monkeypatch, {'failing': failing, 'good': _GoodPlugin})

    manager.load_plugin_module(_MODNAME)

    assert _pids(manager) == {'good'}
    _plugin(manager, 'good', _GoodPlugin)


@pytest.mark.parametrize('failing', (_UnavailablePlugin, _BrokenPlugin))
def test_failed_init_later_plugin(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, failing: type[FritPlugin[Any]]) -> None:
    '''A plugin that fails to initialize MUST NOT be registered using the instance of an earlier plugin.'''
    _install_module(monkeypatch, {'good': _GoodPlugin, 'failing': failing})

    manager.load_plugin_module(_MODNAME)

    assert _pids(manager) == {'good'}


@pytest.mark.parametrize('kind', tuple(PluginKind))
def test_load_plugins_by_kind(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, kind: PluginKind) -> None:
    '''Loading a kind MUST load every unloaded plugin providing it, and only those plugins.'''
    pids = tuple(f'{k.value}{i}' for k in PluginKind for i in range(2))
    _install_module(monkeypatch, {pid: _KindPlugin for pid in pids})
    manager.load_plugin_module(_MODNAME, config={pid: {'kinds': (PluginKind(pid[:-1]),)} for pid in pids})

    manager.load_plugins(kind)

    expected = {pid for pid in pids if pid.startswith(kind.value)}
    assert _pids(manager, PluginState.LOADED) == expected
    assert _pids(manager, PluginState.UNLOADED) == set(pids) - expected
    assert {pid for pid in pids if _plugin(manager, pid, _KindPlugin).loaded} == expected


def test_load_plugins_multiple_kinds(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A plugin providing several kinds MUST be loaded exactly once, even when more than one of its kinds is requested.'''
    _install_module(monkeypatch, {'multi': _KindPlugin, 'dat': _KindPlugin})
    manager.load_plugin_module(_MODNAME, config={
        'multi': {'kinds': (PluginKind.ROM, PluginKind.PATCH)},
        'dat': {'kinds': (PluginKind.DAT,)},
    })

    manager.load_plugins(PluginKind.ROM, PluginKind.PATCH)
    manager.load_plugins(PluginKind.PATCH)

    assert _pids(manager, PluginState.LOADED) == {'multi'}


def test_load_plugins_rechecks_provided_kinds(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A plugin that starts providing a kind after an earlier load call MUST be loaded by a later call.'''
    _install_module(monkeypatch, {'late': _KindPlugin})
    manager.load_plugin_module(_MODNAME, config={'late': {'kinds': ()}})
    plugin = _plugin(manager, 'late', _KindPlugin)

    manager.load_plugins(PluginKind.ROM)
    assert not plugin.loaded

    plugin.kinds = (PluginKind.ROM,)
    manager.load_plugins(PluginKind.ROM)
    assert plugin.loaded


def test_load_plugin_module_options(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Configuration MUST be passed to plugins, excluded plugins MUST be skipped, and neither argument may be mutated.'''
    _install_module(monkeypatch, {'rom': _KindPlugin, 'good': _GoodPlugin})
    config = frozendict(rom=frozendict(kinds=(PluginKind.ROM,)))
    exclude = ('good',)

    manager.load_plugin_module(_MODNAME, config=config, exclude=exclude)

    assert _pids(manager) == {'rom'}
    assert _plugin(manager, 'rom', _KindPlugin).kinds == (PluginKind.ROM,)
    assert config == frozendict(rom=frozendict(kinds=(PluginKind.ROM,)))
    assert exclude == ('good',)


def test_load_plugin_module_twice(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Loading an already loaded module MUST NOT initialize its plugins again.'''
    _install_module(monkeypatch, {'good': _GoodPlugin})
    manager.load_plugin_module(_MODNAME)
    plugin = _plugin(manager, 'good', _GoodPlugin)

    manager.load_plugin_module(_MODNAME)

    assert _plugin(manager, 'good', _GoodPlugin) is plugin


def test_load_non_plugin_module(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Loading a module that is not a plugin module MUST raise PluginException.'''
    monkeypatch.setitem(sys.modules, _MODNAME, ModuleType(_MODNAME))

    with pytest.raises(PluginException):
        manager.load_plugin_module(_MODNAME)

    assert manager.modules() == ()


def test_query(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Modules and plugins MUST be reported in load order with their current state.'''
    _install_module(monkeypatch, {'good': _GoodPlugin, 'dat': _KindPlugin})
    manager.load_plugin_module(_MODNAME, config={'dat': {'kinds': (PluginKind.DAT,)}})
    manager.load_plugins(PluginKind.ROM)

    assert manager.modules() == (PluginModuleInfo(module=_MODNAME, name='Test Plugins', version='1.0'),)
    assert manager.plugins() == (
        PluginInfo(module=_MODNAME, plugin_id='good', name='Good Plugin', state=PluginState.LOADED),
        PluginInfo(module=_MODNAME, plugin_id='dat', name='Kind Plugin', state=PluginState.UNLOADED),
    )


def test_module_functions(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The module-level functions MUST operate on PLUGIN_MANAGER.'''
    default = PluginManager()
    monkeypatch.setattr(export_module, 'PLUGIN_MANAGER', default)
    _install_module(monkeypatch, {'good': _GoodPlugin})

    export_module.load_plugin_module(_MODNAME)
    export_module.load_plugins(PluginKind.ROM)

    assert _pids(default, PluginState.LOADED) == {'good'}


def test_default_manager() -> None:
    '''PLUGIN_MANAGER MUST be a PluginManager.'''
    assert isinstance(PLUGIN_MANAGER, PluginManager)


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name


def test_empty_name() -> None:
    '''Defining a plugin class with an empty name MUST raise PluginException.'''
    with pytest.raises(PluginException):
        class _Unnamed(FritPlugin, name=''):
            __slots__ = ()


def test_default_provides() -> None:
    '''Plugins MUST NOT report providing any kind of functionality by default.'''
    class _Default(FritPlugin, name='Default'):
        __slots__ = ()

        def plugin_load(self: Self) -> None:
            pass

    plugin = _Default(None)
    assert plugin.config is None
    assert not plugin.plugin_provides_rom_formats
    assert not plugin.plugin_provides_patch_formats
    assert not plugin.plugin_provides_container_formats
    assert not plugin.plugin_provides_dat_formats


class _AbstractBase(FritPlugin):
    '''Unnamed intermediate base class.'''
    __slots__ = ()


class _NamedAbstract(FritPlugin, name='Named Abstract'):
    '''Named plugin class that does not implement plugin_load().'''
    __slots__ = ()


class _FromBase(_AbstractBase, name='From Base'):
    '''Plugin derived from an unnamed intermediate base class.'''
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pass


class _UnnamedConcrete(_FromBase):
    '''Concrete subclass that does not define its own name.'''
    __slots__ = ()


def test_intermediate_base() -> None:
    '''Unnamed intermediate base classes MUST be allowed, and named subclasses MUST get their own metadata.'''
    assert 'META' not in vars(_AbstractBase)
    assert _FromBase.META.name == 'From Base'


def test_valid_plugin_ids(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Plugin IDs made of ASCII letters, digits, `-`, and `_` MUST be accepted.'''
    _install_module(monkeypatch, {'Az09-_': _GoodPlugin, 'base': _FromBase})

    manager.load_plugin_module(_MODNAME)

    assert _pids(manager) == {'Az09-_', 'base'}


@pytest.mark.parametrize('plugins', (
    pytest.param({'': _GoodPlugin}, id='empty-id'),
    pytest.param({'a.b': _GoodPlugin}, id='dot-id'),
    pytest.param({'é': _GoodPlugin}, id='non-ascii-id'),
    pytest.param({'a\n': _GoodPlugin}, id='trailing-newline-id'),
    pytest.param({1: _GoodPlugin}, id='non-str-id'),
    pytest.param({'x': object}, id='not-plugin'),
    pytest.param({'x': _GoodPlugin(None)}, id='instance'),
    pytest.param({'x': _AbstractBase}, id='unnamed-abstract'),
    pytest.param({'x': _UnnamedConcrete}, id='unnamed-concrete'),
    pytest.param({'x': _NamedAbstract}, id='named-abstract'),
))
def test_invalid_plugin_entries(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, plugins: Mapping[str, type[FritPlugin[Any]]]) -> None:
    '''An invalid plugin ID or class MUST cause the whole module to be rejected.'''
    _install_module(monkeypatch, {'good': _GoodPlugin, **plugins})

    with pytest.raises(PluginException):
        manager.load_plugin_module(_MODNAME)

    assert manager.modules() == ()
    assert manager.plugins() == ()


def test_unknown_plugin_ids_warn(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''Configuration or exclusions for plugin IDs that the module does not provide MUST be warned about.'''
    caplog.set_level(logging.WARNING)
    _install_module(monkeypatch, {'good': _GoodPlugin})

    manager.load_plugin_module(_MODNAME, config={'missing': {}}, exclude=('absent',))

    assert {r.getMessage() for r in caplog.records if r.levelname == 'WARNING'} == {
        f'Plugin module "{_MODNAME}" does not provide a plugin with ID "missing".',
        f'Plugin module "{_MODNAME}" does not provide a plugin with ID "absent".',
    }


@dataclass(kw_only=True, frozen=True, slots=True)
class _EventConfig:
    '''Configuration for _EventPlugin.'''
    events: list[tuple[str, str]]
    pid: str
    fail_load: Exception | None = None
    fail_unload: bool = False


class _EventPlugin(FritPlugin[_EventConfig], name='Event Plugin', config=_EventConfig):
    '''ROM plugin that records lifecycle events, optionally failing in plugin_load() or plugin_unload().'''
    __slots__ = ()

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        return True

    def plugin_load(self: Self) -> None:
        self.config.events.append(('load', self.config.pid))

        if self.config.fail_load is not None:
            raise self.config.fail_load

    def plugin_unload(self: Self) -> None:
        self.config.events.append(('unload', self.config.pid))

        if self.config.fail_unload:
            raise RuntimeError('unload failed')


class _BrokenProvidesPlugin(FritPlugin, name='Broken Provides Plugin'):
    '''Plugin whose plugin_provides_* check raises.'''
    __slots__ = ()

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        raise RuntimeError('broken')

    def plugin_load(self: Self) -> None:
        raise AssertionError('must not be called')


def _event_config(events: list[tuple[str, str]], **extra: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    '''Build the configuration for event plugins named a, b, and c.'''
    return {pid: {'events': events, 'pid': pid, **extra.get(pid, {})} for pid in ('a', 'b', 'c')}


@pytest.mark.parametrize('error', (PluginUnavailable('unavailable'), RuntimeError('broken')), ids=('unavailable', 'exception'))
def test_load_failure_isolated(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, error: Exception) -> None:
    '''A plugin whose plugin_load() raises MUST be marked failed, MUST NOT be retried, and MUST NOT stop other plugins loading.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {pid: _EventPlugin for pid in ('a', 'b', 'c')})
    manager.load_plugin_module(_MODNAME, config=_event_config(events, b={'fail_load': error}))

    manager.load_plugins(PluginKind.ROM)
    manager.load_plugins(PluginKind.ROM)

    assert events == [('load', 'a'), ('load', 'b'), ('load', 'c')]
    assert _pids(manager, PluginState.LOADED) == {'a', 'c'}
    assert _pids(manager, PluginState.FAILED) == {'b'}


def test_provides_failure_isolated(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A plugin whose plugin_provides_* check raises MUST be marked failed without stopping other plugins loading.'''
    _install_module(monkeypatch, {'broken': _BrokenProvidesPlugin, 'good': _GoodPlugin})
    manager.load_plugin_module(_MODNAME)

    manager.load_plugins(PluginKind.ROM)

    assert _pids(manager, PluginState.FAILED) == {'broken'}
    assert _pids(manager, PluginState.LOADED) == {'good'}


def test_shutdown(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Shutdown MUST unload only successfully loaded plugins, in reverse load order, once, despite unload errors.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {pid: _EventPlugin for pid in ('a', 'b', 'c')} | {'dat': _KindPlugin})
    config = _event_config(events, a={'fail_unload': True}, b={'fail_load': RuntimeError('broken')})
    manager.load_plugin_module(_MODNAME, config=config | {'dat': {'kinds': (PluginKind.DAT,)}})
    manager.load_plugins(PluginKind.ROM)
    events.clear()

    manager.shutdown()
    manager.shutdown()

    assert events == [('unload', 'c'), ('unload', 'a')]
    assert _pids(manager, PluginState.SHUT_DOWN) == {'a', 'c'}
    assert _pids(manager, PluginState.FAILED) == {'b'}
    assert _pids(manager, PluginState.UNLOADED) == {'dat'}


def test_closed_manager(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A manager that has been shut down MUST refuse to load modules or plugins.'''
    _install_module(monkeypatch, {'good': _GoodPlugin})
    manager.shutdown()

    with pytest.raises(PluginException):
        manager.load_plugin_module(_MODNAME)

    with pytest.raises(PluginException):
        manager.load_plugins(PluginKind.ROM)


@pytest.mark.parametrize('api_version', (0, 2, '1', 1.0, True), ids=repr)
def test_api_version_mismatch(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, api_version: object) -> None:
    '''A plugin module MUST be rejected unless it declares exactly the current plugin API version as an int.'''
    monkeypatch.setattr(export_module, 'PLUGIN_API_VERSION', 1)
    _install_module(monkeypatch, {'good': _GoodPlugin}, api_version=api_version)

    with pytest.raises(PluginException):
        manager.load_plugin_module(_MODNAME)

    assert manager.modules() == ()


def test_api_version_missing(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A module without FRIT_PLUGIN_API_VERSION MUST NOT be treated as a plugin module.'''
    _install_module(monkeypatch, {'good': _GoodPlugin})
    monkeypatch.delattr(sys.modules[_MODNAME], 'FRIT_PLUGIN_API_VERSION')

    with pytest.raises(PluginException):
        manager.load_plugin_module(_MODNAME)


@dataclass(kw_only=True, frozen=True, slots=True)
class _OptionsConfig:
    '''Configuration with a required and an optional option.'''
    path: str
    level: int = 1


class _OptionsPlugin(FritPlugin[_OptionsConfig], name='Options Plugin', config=_OptionsConfig):
    '''Plugin with configuration options.'''
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pass


def test_config_constructed(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Plugins MUST receive their configuration as an instance of their declared configuration dataclass.'''
    _install_module(monkeypatch, {'full': _OptionsPlugin, 'partial': _OptionsPlugin, 'none': _GoodPlugin})

    manager.load_plugin_module(_MODNAME, config={'full': {'path': '/a', 'level': 3}, 'partial': {'path': '/b'}, 'none': {}})

    assert _plugin(manager, 'full', _OptionsPlugin).config == _OptionsConfig(path='/a', level=3)
    assert _plugin(manager, 'partial', _OptionsPlugin).config == _OptionsConfig(path='/b')
    assert _plugin(manager, 'none', _GoodPlugin).config is None


@pytest.mark.parametrize(('plugin', 'values'), (
    pytest.param(_OptionsPlugin, None, id='missing-config'),
    pytest.param(_OptionsPlugin, {'level': 2}, id='missing-option'),
    pytest.param(_OptionsPlugin, {'path': '/a', 'bogus': 1}, id='unknown-option'),
    pytest.param(_GoodPlugin, {'path': '/a'}, id='no-config-accepted'),
))
def test_invalid_config(
    monkeypatch: pytest.MonkeyPatch,
    manager: PluginManager,
    caplog: pytest.LogCaptureFixture,
    plugin: type[FritPlugin[Any]],
    values: Mapping[str, object] | None,
) -> None:
    '''A plugin with invalid configuration MUST be skipped with an error, without affecting other plugins.'''
    caplog.set_level(logging.WARNING)
    _install_module(monkeypatch, {'bad': plugin, 'good': _GoodPlugin})

    manager.load_plugin_module(_MODNAME, config={} if values is None else {'bad': values})

    assert _pids(manager) == {'good'}
    assert any(r.levelname == 'ERROR' and 'Invalid configuration for plugin bad' in r.getMessage() for r in caplog.records)


def test_config_requires_name() -> None:
    '''Declaring configuration on an unnamed plugin class MUST raise PluginException.'''
    with pytest.raises(PluginException):
        class _Unnamed(FritPlugin[_OptionsConfig], config=_OptionsConfig):
            __slots__ = ()


@pytest.mark.parametrize('config', (dict, _OptionsConfig(path='/a')), ids=('not-dataclass', 'instance'))
def test_config_must_be_dataclass(config: type[object]) -> None:
    '''Declaring configuration that is not a dataclass type MUST raise PluginException.'''
    with pytest.raises(PluginException):
        class _Bad(FritPlugin[object], name='Bad', config=config):
            __slots__ = ()


def test_discover_plugin_modules(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''Discovery MUST return the sorted, unique module names from the plugin entry point group, skipping object references.'''
    caplog.set_level(logging.WARNING)
    group = export_module.PLUGIN_ENTRY_POINT_GROUP
    advertised = (
        EntryPoint(name='b', value='pkg_b.plugins', group=group),
        EntryPoint(name='a', value='pkg_a.plugins', group=group),
        EntryPoint(name='a2', value='pkg_a.plugins', group=group),
        EntryPoint(name='obj', value='pkg_c.plugins:PLUGINS', group=group),
    )
    requested = []

    def fake_entry_points(*, group: str) -> tuple[EntryPoint, ...]:
        requested.append(group)
        return advertised

    monkeypatch.setattr(export_module, 'entry_points', fake_entry_points)

    assert export_module.discover_plugin_modules() == ('pkg_a.plugins', 'pkg_b.plugins')
    assert requested == ['frit.plugins']
    assert [r.levelname for r in caplog.records] == ['WARNING']


class _ReentrantPlugin(FritPlugin, name='Reentrant Plugin'):
    '''ROM plugin that loads ROM plugins again from plugin_load(), as a registry read made while registering formats does.'''
    __slots__ = ()

    MANAGER: PluginManager | None = None
    STATES: list[PluginState] = []

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        return True

    def plugin_load(self: Self) -> None:
        assert self.MANAGER is not None
        self.STATES.append(next(i.state for i in self.MANAGER.plugins() if i.plugin_id == 'reentrant'))
        self.MANAGER.load_plugins(PluginKind.ROM)


def test_reentrant_load(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Loading plugins from within plugin_load() MUST NOT load the plugin being loaded again, but MUST load other plugins.'''
    monkeypatch.setattr(_ReentrantPlugin, 'MANAGER', manager)
    monkeypatch.setattr(_ReentrantPlugin, 'STATES', [])
    _install_module(monkeypatch, {'reentrant': _ReentrantPlugin, 'good': _GoodPlugin})
    manager.load_plugin_module(_MODNAME)

    manager.load_plugins(PluginKind.ROM)

    assert _ReentrantPlugin.STATES == [PluginState.LOADING]
    assert _pids(manager, PluginState.LOADED) == {'reentrant', 'good'}


def test_closed_property(manager: PluginManager) -> None:
    '''The closed property MUST report whether the manager has been shut down.'''
    assert not manager.closed
    manager.shutdown()
    assert manager.closed


def test_default_modules(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Default modules MUST be loaded once, in the order they were added, the first time plugins are loaded.'''
    _install_module(monkeypatch, {'good': _GoodPlugin}, modname='_frit_test_default_a')
    _install_module(monkeypatch, {'other': _GoodPlugin}, modname='_frit_test_default_b')
    manager.add_default_module('_frit_test_default_b')
    manager.add_default_module('_frit_test_default_a')
    manager.add_default_module('_frit_test_default_b')

    assert manager.default_modules == ('_frit_test_default_b', '_frit_test_default_a')
    assert manager.modules() == ()

    manager.load_plugins(PluginKind.ROM)
    manager.load_plugins(PluginKind.ROM)

    assert [i.module for i in manager.modules()] == ['_frit_test_default_b', '_frit_test_default_a']
    assert [i.plugin_id for i in manager.plugins()] == ['other', 'good']
    assert _pids(manager, PluginState.LOADED) == {'other', 'good'}


def test_default_modules_explicit_and_disabled(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Default modules that were loaded explicitly or disabled MUST NOT be loaded as default modules.'''
    _install_module(monkeypatch, {'good': _GoodPlugin, 'rom': _KindPlugin}, modname='_frit_test_default_a')
    _install_module(monkeypatch, {'good': _GoodPlugin}, modname='_frit_test_default_b')
    manager.add_default_module('_frit_test_default_a')
    manager.add_default_module('_frit_test_default_b')
    manager.load_plugin_module('_frit_test_default_a', config={'rom': {'kinds': (PluginKind.ROM,)}}, exclude=('good',))
    manager.disable_module('_frit_test_default_b')

    manager.load_plugins(PluginKind.ROM)

    assert [i.module for i in manager.modules()] == ['_frit_test_default_a']
    assert {(i.module, i.plugin_id) for i in manager.plugins()} == {('_frit_test_default_a', 'rom')}

    with pytest.raises(PluginException, match='disabled'):
        manager.load_plugin_module('_frit_test_default_b')

    with pytest.raises(PluginException, match='already loaded'):
        manager.disable_module('_frit_test_default_a')


def test_default_module_failure(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''A default module that cannot be loaded MUST be logged and not tried again, without stopping other default modules.'''
    caplog.set_level(logging.WARNING)
    _install_module(monkeypatch, {'good': _GoodPlugin})
    manager.add_default_module('_frit_test_missing_module')
    manager.add_default_module(_MODNAME)

    manager.load_plugins(PluginKind.ROM)
    manager.load_plugins(PluginKind.ROM)

    assert [i.module for i in manager.modules()] == [_MODNAME]
    assert [r.getMessage() for r in caplog.records if r.levelname == 'ERROR'] == [
        'Exception encountered while loading default plugin module _frit_test_missing_module',
    ]


def test_load_default_modules_closed(manager: PluginManager) -> None:
    '''Loading default modules with a manager that was shut down MUST raise PluginException.'''
    manager.shutdown()

    with pytest.raises(PluginException):
        manager.load_default_modules()


class _ListRegistry:
    '''Registry recording the formats registered with it.'''
    __slots__ = ('formats',)

    def __init__(self: Self) -> None:
        self.formats: list[object] = []

    def register(self: Self, fmt: object, /, *, owner: object = None) -> None:
        if fmt == 'fail':
            raise RuntimeError('cannot register')

        self.formats.append(fmt)

    def unregister_owner(self: Self, owner: object, /) -> tuple[str, ...]:
        removed = tuple(reversed(self.formats))
        self.formats.clear()
        return tuple(map(str, removed))


_REGISTRY: Final = _ListRegistry()


@pytest.mark.parametrize('kind', tuple(PluginKind))
def test_format_plugin(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, kind: PluginKind) -> None:
    '''Format plugins MUST provide only their kind, and MUST register the FORMATS of their modules in order when loaded.'''
    registry = _ListRegistry()
    for modname, formats in (('_frit_test_formats_a', ('a1', 'a2')), ('_frit_test_formats_b', ('b1',))):
        module = ModuleType(modname)
        vars(module).update(FORMATS=formats)
        monkeypatch.setitem(sys.modules, modname, module)

    plugin_cls = format_plugin(
        'test', module=_MODNAME, name='Test Formats', kind=kind, registry=lambda: registry,
        modules=['_frit_test_formats_b', '_frit_test_formats_a'],
    )
    _install_module(monkeypatch, {'test': plugin_cls})
    manager.load_plugin_module(_MODNAME)
    plugin = _plugin(manager, 'test', FormatPlugin)

    assert plugin_cls.__name__ == plugin_cls.__qualname__ == 'FormatPlugin[test]'
    assert plugin_cls.__module__ == _MODNAME
    assert plugin_cls.META.name == 'Test Formats'
    assert {k for k in PluginKind if getattr(plugin, f'plugin_provides_{k.value}_formats')} == {kind}

    manager.load_plugins(kind)

    assert registry.formats == ['b1', 'a1', 'a2']
    assert _pids(manager, PluginState.LOADED) == {'test'}


class _FormatsBase(FormatPlugin, kind=PluginKind.PATCH, registry=lambda: _REGISTRY, modules=('_frit_test_formats',)):
    '''Unnamed format plugin base class specifying its formats.'''
    __slots__ = ()


class _NamedFormats(_FormatsBase, name='Named Formats'):
    '''Format plugin inheriting its formats from its base class.'''
    __slots__ = ()


def test_format_plugin_inherited() -> None:
    '''Named format plugins MAY inherit the kind, registry, and modules of an unnamed base class.'''
    assert _NamedFormats.KIND is PluginKind.PATCH
    assert _NamedFormats.MODULES == ('_frit_test_formats',)
    assert _NamedFormats.REGISTRY() is _REGISTRY
    assert 'META' not in vars(_FormatsBase)


@pytest.mark.parametrize('params', (
    pytest.param({'name': 'Missing'}, id='named-without-formats'),
    pytest.param({'kind': PluginKind.ROM}, id='kind-only'),
    pytest.param({'kind': PluginKind.ROM, 'registry': lambda: _REGISTRY}, id='no-modules'),
    pytest.param({'registry': lambda: _REGISTRY, 'modules': ('x',)}, id='no-kind'),
    pytest.param({'kind': PluginKind.ROM, 'modules': ('x',)}, id='no-registry'),
))
def test_format_plugin_invalid(params: dict[str, Any]) -> None:
    '''Format plugins MUST be rejected unless their kind, registry, and modules are all given or inherited.'''
    with pytest.raises(PluginException):
        type('_Invalid', (FormatPlugin,), {'__slots__': ()}, **params)


def test_format_plugin_unload(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Format plugins MUST unregister their formats when unloaded, and when loading fails part way through.'''
    registry = _ListRegistry()
    module = ModuleType('_frit_test_formats_a')
    vars(module).update(FORMATS=('a1', 'a2'))
    monkeypatch.setitem(sys.modules, '_frit_test_formats_a', module)
    failing = ModuleType('_frit_test_formats_fail')
    vars(failing).update(FORMATS=('f1', 'fail'))
    monkeypatch.setitem(sys.modules, '_frit_test_formats_fail', failing)

    good = format_plugin(
        'good', module=_MODNAME, name='Good', kind=PluginKind.PATCH, registry=lambda: registry, modules=('_frit_test_formats_a',),
    )(None)
    good.plugin_load()

    assert registry.formats == ['a1', 'a2']

    good.plugin_unload()

    assert registry.formats == []

    bad = format_plugin(
        'bad', module=_MODNAME, name='Bad', kind=PluginKind.PATCH, registry=lambda: registry, modules=('_frit_test_formats_fail',),
    )(None)

    with pytest.raises(RuntimeError):
        bad.plugin_load()

    assert registry.formats == []
