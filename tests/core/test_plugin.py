# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.plugin.'''

import logging

from dataclasses import dataclass, field, fields, replace
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast
lazy import gc
lazy import sys
lazy import warnings

lazy from contextlib import nullcontext
lazy from importlib import import_module
lazy from importlib.metadata import EntryPoint
lazy from types import ModuleType, SimpleNamespace
lazy from weakref import ref

import pytest

from frit.core.plugin import BUILTIN_MODULES, FormatPlugin, FritPlugin, PluginKind, PluginRef, PluginUnavailable
lazy import frit.core.plugin as export_module

lazy from frit.core.plugin import (
    _PROVIDES_PROPERTIES,
    KEEP,
    PLUGIN_API_VERSION,
    PLUGIN_MANAGER,
    FormatPluginConfig,
    PluginConfigRequirement,
    PluginException,
    PluginInfo,
    PluginManager,
    PluginModuleInfo,
    PluginReloadError,
    PluginState,
    ROMInfoCacheAction,
    _PluginMeta,
    format_plugin,
    validate_format_options,
)
lazy from frit.core.rom.convert import ConversionOption, ROMConverter
lazy from frit.core.types.warnings import PluginWarning

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

_MODNAME: Final = '_frit_test_plugins'


class _GoodPlugin(FritPlugin, name='Good Plugin'):
    '''Plugin that initializes and loads successfully.'''
    __slots__ = ()

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        return True

    def plugin_load(self: Self) -> None:
        pass


@pytest.mark.parametrize('module', BUILTIN_MODULES)
def test_builtin_rom_info_cache_default(module: str) -> None:
    '''Built-in plugins MUST keep cached ROM reports by default.'''
    for plugin in import_module(module).FRIT_PLUGINS.values():
        instance = object.__new__(plugin)
        assert instance.rom_info_cache_action('test-format', '1000.0.0', '1000.0.1') is ROMInfoCacheAction.KEEP


def test_external_rom_info_cache_default() -> None:
    '''Third-party plugins MUST invalidate cached results without an explicit hook.'''
    assert _GoodPlugin(None).rom_info_cache_action('test-format', '1', '2') is ROMInfoCacheAction.REFRESH_ALL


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

    @property
    def plugin_provides_naming_formats(self: Self) -> bool:
        return PluginKind.NAMING in self.kinds

    @property
    def plugin_provides_databases(self: Self) -> bool:
        return PluginKind.DATABASE in self.kinds

    def plugin_load(self: Self) -> None:
        assert not self.loaded
        self.loaded = True


@pytest.fixture
def manager() -> PluginManager:
    '''Provide a fresh plugin manager.'''
    return PluginManager()


def _install_module(
    monkeypatch: pytest.MonkeyPatch,
    plugins: object,
    modname: str = _MODNAME,
    api_version: object = None,
) -> None:
    '''Install a synthetic plugin module under the given name, targeting the current plugin API version by default.'''
    module = ModuleType(modname)
    vars(module).update(
        FRIT_PLUGIN_API_MIN_VERSION=PLUGIN_API_VERSION if api_version is None else api_version,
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

    expected = {pid for pid in pids if PluginKind(pid[:-1]) is kind}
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
        PluginInfo(
            module=_MODNAME, plugin_id='dat', name='Kind Plugin', state=PluginState.UNLOADED, config=_KindConfig(kinds=(PluginKind.DAT,)),
        ),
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
    assert not plugin.plugin_provides_naming_formats
    assert not plugin.plugin_provides_databases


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


def test_unknown_plugin_ids_warn(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Configuration or exclusions for plugin IDs that the module does not provide MUST be warned about.'''
    _install_module(monkeypatch, {'good': _GoodPlugin})

    with pytest.warns(PluginWarning) as caught:
        manager.load_plugin_module(_MODNAME, config={'missing': {}}, exclude=('absent',))

    assert {str(warning.message) for warning in caught} == {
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


@pytest.mark.parametrize(('host', 'minimum', 'maximum', 'error'), (
    ((1, 0), 1, None, None),
    ((1, 3), (1, 3), (1, 3), None),
    ((1, 2), (1, 3), 1, 'but version 1.2 is provided'),
    ((1, 4), 1, (1, 3), 'but version 1.4 is provided'),
    ((2, 0), 1, None, 'but version 2.0 is provided'),
    ((2, 0), (1, 2), 2, None),
    ((1, 2**32 - 1), 1, 1, None),
    ((1, 0), (1, 3), (1, 2), 'minimum plugin API version greater than its maximum'),
    ((1, 0), (1, 2**32), None, 'invalid FRIT_PLUGIN_API_MIN_VERSION'),
    ((1, 0), (1, -1), None, 'invalid FRIT_PLUGIN_API_MIN_VERSION'),
    ((1, 0), (True, 0), None, 'invalid FRIT_PLUGIN_API_MIN_VERSION'),
    ((1, 0), 0, None, 'invalid FRIT_PLUGIN_API_MIN_VERSION'),
    ((1, 0), '1', None, 'invalid FRIT_PLUGIN_API_MIN_VERSION'),
    ((1, 0), 1.0, None, 'invalid FRIT_PLUGIN_API_MIN_VERSION'),
    ((1, 0), True, None, 'invalid FRIT_PLUGIN_API_MIN_VERSION'),
    ((1, 0), (1,), None, 'invalid FRIT_PLUGIN_API_MIN_VERSION'),
    ((1, 0), 1, (1, False), 'invalid FRIT_PLUGIN_API_MAX_VERSION'),
))
def test_api_version_range(
    monkeypatch: pytest.MonkeyPatch, manager: PluginManager, host: tuple[int, int],
    minimum: object, maximum: object, error: str | None,
) -> None:
    '''Check bound normalization and ordering before invoking the factory.'''
    calls: list[tuple[int, int]] = []

    def factory(major: int, minor: int) -> Mapping[str, type[FritPlugin[Any]]]:
        calls.append((major, minor))
        return {'good': _GoodPlugin}

    monkeypatch.setattr(export_module, 'PLUGIN_API_VERSION', host)
    _install_module(monkeypatch, factory, api_version=minimum)
    if maximum is not None:
        monkeypatch.setattr(sys.modules[_MODNAME], 'FRIT_PLUGIN_API_MAX_VERSION', maximum, raising=False)

    if error is None:
        manager.load_plugin_module(_MODNAME)
        manager.load_plugins(PluginKind.ROM)
        assert isinstance(_plugin(manager, 'good', _GoodPlugin), _GoodPlugin)
        assert calls == [host]
    else:
        with pytest.raises(PluginException, match=error):
            manager.load_plugin_module(_MODNAME)
        assert calls == []
        assert manager.modules() == ()


@pytest.mark.parametrize(('result', 'error'), (
    (None, 'factory did not return a mapping'),
    ({'invalid.id': _GoodPlugin}, 'invalid ID'),
    (ValueError('bad factory'), 'factory failed: bad factory'),
))
def test_invalid_plugin_factory(
    monkeypatch: pytest.MonkeyPatch, manager: PluginManager, result: object, error: str,
) -> None:
    '''Reject malformed factory results and surface exceptions with the module name.'''
    def factory(major: int, minor: int) -> object:
        if isinstance(result, Exception):
            raise result
        return result

    _install_module(monkeypatch, factory)
    with pytest.raises(PluginException, match=error) as exc:
        manager.load_plugin_module(_MODNAME)
    assert _MODNAME in str(exc.value)
    assert manager.modules() == ()


def test_api_version_missing(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A module without FRIT_PLUGIN_API_MIN_VERSION MUST NOT be treated as a plugin module.'''
    _install_module(monkeypatch, {'good': _GoodPlugin})
    monkeypatch.delattr(sys.modules[_MODNAME], 'FRIT_PLUGIN_API_MIN_VERSION')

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


@dataclass(kw_only=True, frozen=True, slots=True)
class _FeatureConfig:
    '''Configuration for optional plugin functionality.'''
    enabled: bool = True
    endpoint: str | None = None
    timeout: int = field(default=10, init=False)


def test_config_requirements(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''The manager MUST report explicit input separately from defaults and update it on reload.'''
    declarations = {'enabled': 'Controls remote file lookup.', 'endpoint': 'Remote file lookup requires a server address.'}

    class _Features(FritPlugin[_FeatureConfig], name='Features', config=_FeatureConfig, config_requirements=declarations):
        __slots__ = ()

        @property
        def plugin_provides_rom_formats(self: Self) -> bool:
            return True

        def plugin_load(self: Self) -> None:
            pass

    assert _Features.META.config_requirements == declarations
    declarations.clear()
    _install_module(monkeypatch, {'features': _Features})
    manager.load_plugin_module(_MODNAME)
    initial, = manager.plugins()
    assert initial.state is PluginState.UNLOADED
    assert initial.config_requirements == {
        'enabled': PluginConfigRequirement(description='Controls remote file lookup.', specified=False),
        'endpoint': PluginConfigRequirement(description='Remote file lookup requires a server address.', specified=False),
    }

    manager.load_plugins(PluginKind.ROM)
    assert manager.plugins()[0].config_requirements == initial.config_requirements

    supplied: dict[str, object] = {'enabled': False, 'endpoint': None}
    manager.reload_plugin(_MODNAME, 'features', supplied)
    supplied.clear()
    configured, = manager.plugins()
    assert configured.state is PluginState.LOADED
    assert configured.config_requirements == {
        'enabled': PluginConfigRequirement(description='Controls remote file lookup.', specified=True),
        'endpoint': PluginConfigRequirement(description='Remote file lookup requires a server address.', specified=True),
    }

    manager.reload_plugin(_MODNAME, 'features', KEEP)
    assert manager.plugins()[0] == configured
    manager.reload_plugin(_MODNAME, 'features', {'endpoint': 'example.invalid'})
    assert not manager.plugins()[0].config_requirements['enabled'].specified
    assert manager.plugins()[0].config_requirements['endpoint'].specified
    manager.reload_plugin(_MODNAME, 'features', None)
    assert manager.plugins()[0].config_requirements == initial.config_requirements


@pytest.mark.parametrize(('params', 'error'), (
    pytest.param({'config_requirements': {'enabled': 'Lookup'}}, 'define a name', id='unnamed'),
    pytest.param({'name': 'Bad', 'config_requirements': {'enabled': 'Lookup'}}, 'configuration dataclass', id='no-schema'),
    pytest.param(
        {'name': 'Bad', 'config': _FeatureConfig, 'config_requirements': {'timeout': 'Lookup'}},
        'Unknown FRIT plugin configuration option', id='non-init-field',
    ),
    pytest.param(
        {'name': 'Bad', 'config': _FeatureConfig, 'config_requirements': {'typo': 'Lookup'}},
        'Unknown FRIT plugin configuration option', id='unknown-option',
    ),
    pytest.param(
        {'name': 'Bad', 'config': _FeatureConfig, 'config_requirements': {'enabled': ' '}},
        'must have a description', id='blank-description',
    ),
    pytest.param(
        {'name': 'Bad', 'config': _FeatureConfig, 'config_requirements': {'enabled': 1}},
        'must have a description', id='non-string-description',
    ),
))
def test_invalid_config_requirements(params: dict[str, Any], error: str) -> None:
    '''Invalid configuration requirements MUST be rejected when the class is defined.'''
    with pytest.raises(PluginException, match=error):
        class _Bad(FritPlugin, **params):
            __slots__ = ()


def test_discover_plugin_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Discovery MUST return the sorted, unique module names from the plugin entry point group, skipping object references.'''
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

    with pytest.warns(PluginWarning, match='Ignoring plugin entry point "obj"') as caught:
        assert export_module.discover_plugin_modules() == ('pkg_a.plugins', 'pkg_b.plugins')

    assert len(caught) == 1
    assert requested == ['frit.plugins']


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


def test_default_module_failure(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A default module that cannot be loaded MUST be warned about and not tried again, without stopping other default modules.'''
    _install_module(monkeypatch, {'good': _GoodPlugin})
    manager.add_default_module('_frit_test_missing_module')
    manager.add_default_module(_MODNAME)

    with pytest.warns(PluginWarning) as caught:
        manager.load_plugins(PluginKind.ROM)
        manager.load_plugins(PluginKind.ROM)

    assert [i.module for i in manager.modules()] == [_MODNAME]
    assert len(caught) == 1
    message = str(caught[0].message)
    assert message.startswith('Exception encountered while loading default plugin module _frit_test_missing_module: ModuleNotFoundError(')
    assert isinstance(caught[0].message, PluginWarning)
    assert isinstance(caught[0].message.__cause__, ModuleNotFoundError)
    assert caught[0].filename == __file__


def test_load_default_modules_closed(manager: PluginManager) -> None:
    '''Loading default modules with a manager that was shut down MUST raise PluginException.'''
    manager.shutdown()

    with pytest.raises(PluginException):
        manager.load_default_modules()


class _ListRegistry:
    '''Registry recording the formats registered with it.'''
    __slots__ = ('formats', 'priorities')

    def __init__(self: Self) -> None:
        self.formats: list[object] = []
        self.priorities: list[int | None] = []

    def register(self: Self, fmt: object, /, *, owner: object = None, priority: int | None = None) -> None:
        if fmt == 'fail':
            raise RuntimeError('cannot register')

        self.formats.append(fmt)
        self.priorities.append(priority)

    def unregister_owner(self: Self, owner: object, /) -> tuple[str, ...]:
        removed = tuple(reversed(self.formats))
        self.formats.clear()
        return tuple(map(str, removed))


_REGISTRY: Final = _ListRegistry()


def test_format_plugin_rejects_database_kind() -> None:
    '''Format plugins MUST NOT provide databases, which are provided by database plugins.'''
    with pytest.raises(PluginException, match='database plugins'):
        format_plugin('test', module=_MODNAME, name='Test', kind=PluginKind.DATABASE, registry=_ListRegistry, modules=('x',))


@pytest.mark.parametrize('kind', tuple(k for k in PluginKind if k is not PluginKind.DATABASE))
def test_format_plugin(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, kind: PluginKind) -> None:
    '''Format plugins MUST provide only their kind and register all FORMATS from their modules.'''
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
    assert {k for k in PluginKind if getattr(plugin, _PROVIDES_PROPERTIES[k])} == {kind}

    manager.load_plugins(kind)

    assert set(registry.formats) == {'a1', 'a2', 'b1'}
    assert registry.priorities == [None, None, None]
    assert _pids(manager, PluginState.LOADED) == {'test'}


class _IdFormat:
    '''Stand-in for a format class, providing only an ID.'''
    __slots__ = ('META',)

    def __init__(self: Self, fmt_id: str) -> None:
        self.META = SimpleNamespace(id=fmt_id)


def _id_formats(monkeypatch: pytest.MonkeyPatch, modname: str, *ids: str) -> tuple[_IdFormat, ...]:
    '''Install a module named `modname` whose FORMATS have the given IDs, and return them.'''
    formats = tuple(map(_IdFormat, ids))
    module = ModuleType(modname)
    vars(module).update(FORMATS=formats)
    monkeypatch.setitem(sys.modules, modname, module)
    return formats


@pytest.mark.parametrize('config, expected', (
    pytest.param(None, [None, None], id='unconfigured'),
    pytest.param({}, [None, None], id='empty'),
    pytest.param({'priorities': {}}, [None, None], id='no-priorities'),
    pytest.param({'priorities': {'a2': 5}}, [None, 5], id='one-format'),
    pytest.param({'priorities': {'a1': 7, 'a2': -3}}, [7, -3], id='all-formats'),
))
def test_format_plugin_priorities(
    monkeypatch: pytest.MonkeyPatch, manager: PluginManager, config: dict[str, Any] | None, expected: list[int | None],
) -> None:
    '''Format plugins MUST register each format under the priority configured for its ID, and otherwise under its own priority.'''
    registry = _ListRegistry()
    formats = _id_formats(monkeypatch, '_frit_test_formats_a', 'a1', 'a2')
    plugin_cls = format_plugin(
        'test', module=_MODNAME, name='Test Formats', kind=PluginKind.PATCH, registry=lambda: registry, modules=('_frit_test_formats_a',),
    )
    _install_module(monkeypatch, {'test': plugin_cls})
    manager.load_plugin_module(_MODNAME, {} if config is None else {'test': config})
    manager.load_plugins(PluginKind.PATCH)

    assert plugin_cls.META.config is FormatPluginConfig
    assert dict(zip(registry.formats, registry.priorities, strict=True)) == dict(zip(formats, expected, strict=True))
    assert _pids(manager, PluginState.LOADED) == {'test'}


def test_format_plugin_config_requirements(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Format plugins created by the factory MUST forward configuration requirement declarations.'''
    plugin = format_plugin(
        'custom', module=_MODNAME, name='Custom Formats', kind=PluginKind.PATCH,
        registry=lambda: _REGISTRY, modules=('_frit_test_formats',),
        config_requirements={'priorities': 'Custom format detection order requires priorities.'},
    )
    _install_module(monkeypatch, {'custom': plugin})
    manager.load_plugin_module(_MODNAME, config={'custom': {'priorities': {}}})
    assert manager.plugins()[0].config_requirements == {
        'priorities': PluginConfigRequirement(description='Custom format detection order requires priorities.', specified=True),
    }


def test_format_plugin_priorities_frozen() -> None:
    '''The configured priorities MUST be stored as a frozendict.'''
    config = FormatPluginConfig(priorities={'a1': 1})

    assert config.priorities == frozendict({'a1': 1})
    assert isinstance(config.priorities, frozendict)


def test_format_plugin_priorities_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Format plugins MUST fail to load, unregistering their formats, when priorities are given for IDs they do not provide.'''
    registry = _ListRegistry()
    _id_formats(monkeypatch, '_frit_test_formats_a', 'a1', 'a2')
    plugin = format_plugin(
        'test', module=_MODNAME, name='Test Formats', kind=PluginKind.PATCH, registry=lambda: registry, modules=('_frit_test_formats_a',),
    )(FormatPluginConfig(priorities={'a1': 1, 'zz': 2, 'b9': 3}))

    with pytest.raises(PluginException, match='not provided by the plugin: b9, zz'):
        plugin.plugin_load()

    assert registry.formats == []


@pytest.mark.parametrize('config', (
    pytest.param({'priorities': 5}, id='not-mapping'),
    pytest.param({'priorities': {'a1': '5'}}, id='string'),
    pytest.param({'priorities': {'a1': True}}, id='bool'),
    pytest.param({'priorities': {'a1': 10000}}, id='above-maximum'),
    pytest.param({'priorities': {1: 5}}, id='non-string-id'),
    pytest.param({'priority': 5}, id='global-priority'),
))
def test_format_plugin_priorities_invalid(
    monkeypatch: pytest.MonkeyPatch, manager: PluginManager, caplog: pytest.LogCaptureFixture, config: dict[str, Any],
) -> None:
    '''Format plugins MUST be skipped when their configuration holds invalid priorities or unknown options.'''
    plugin_cls = format_plugin(
        'test', module=_MODNAME, name='Test Formats', kind=PluginKind.PATCH, registry=lambda: _ListRegistry(), modules=('x',),
    )
    _install_module(monkeypatch, {'test': plugin_cls})
    manager.load_plugin_module(_MODNAME, {'test': config})

    assert _pids(manager, PluginState.LOADED) == set()
    assert any('Invalid configuration for plugin test' in r.getMessage() for r in caplog.records)


class _ExtensionRegistry(_ListRegistry):
    '''Registry that also records the preferred extensions that formats are registered with.'''
    __slots__ = ('extensions',)

    def __init__(self: Self) -> None:
        super().__init__()
        self.extensions: list[str | None] = []

    def register(
        self: Self, fmt: object, /, *, owner: object = None, priority: int | None = None, preferred_extension: str | None = None,
    ) -> None:
        super().register(fmt, owner=owner, priority=priority)
        self.extensions.append(preferred_extension)


def _extension_plugin(
    monkeypatch: pytest.MonkeyPatch, registry: _ListRegistry, kind: PluginKind = PluginKind.PATCH,
) -> type[FormatPlugin]:
    '''Return a plugin that provides the formats `a1`, which can be written as `.x` and `.y`, and `a2`, which has no extensions.'''
    first, second = _id_formats(monkeypatch, '_frit_test_formats_a', 'a1', 'a2')
    first.META.output_extensions = frozenset({'.x', '.y'})
    second.META.output_extensions = frozenset()
    return format_plugin(
        'test', module=_MODNAME, name='Test Formats', kind=kind, registry=lambda: registry, modules=('_frit_test_formats_a',),
    )


def test_format_plugin_preferred_extensions(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Formats MUST be registered with the configured extensions, and registries that do not know the option MUST work without it.'''
    registry = _ExtensionRegistry()
    config = FormatPluginConfig(preferred_extensions={'a1': '.y'})
    plugin = _extension_plugin(monkeypatch, registry)
    validate_format_options(plugin, config)
    plugin(config).plugin_load()

    assert isinstance(config.preferred_extensions, frozendict)
    assert registry.extensions == ['.y', None]
    assert registry.priorities == [None, None]

    old = _ListRegistry()
    _extension_plugin(monkeypatch, old)(FormatPluginConfig()).plugin_load()
    assert len(old.formats) == 2


@pytest.mark.parametrize(('extensions', 'message'), (
    ({'zz': '.x', 'b9': '.x'}, 'not provided by the plugin: b9, zz'),
    ({'a1': '.z'}, "format a1 must be one of .x, .y, not '.z'"),
    ({'a2': '.x'}, "format a2 cannot be set, not '.x'"),
))
def test_format_plugin_preferred_extensions_refused(monkeypatch: pytest.MonkeyPatch, extensions: dict[str, str], message: str) -> None:
    '''Unknown formats and extensions MUST be refused, both when the configuration is checked and when the plugin is loaded.'''
    registry = _ExtensionRegistry()
    config = FormatPluginConfig(preferred_extensions=extensions)
    plugin = _extension_plugin(monkeypatch, registry)

    with pytest.raises(PluginException, match=message):
        validate_format_options(plugin, config)

    with pytest.raises(PluginException, match=message):
        plugin(config).plugin_load()

    assert registry.formats == []


def test_naming_plugin_preferred_extensions() -> None:
    '''Filename parsers have no extensions, so their plugins MUST refuse the option.'''
    from frit.core.file.naming import FRIT_PLUGINS

    plugin = cast('type[FormatPlugin[Any]]', FRIT_PLUGINS['nointro'])

    with pytest.raises(PluginException, match='cannot be given for filename parsers'):
        validate_format_options(plugin, FormatPluginConfig(preferred_extensions={'no-intro': '.x'}))


@pytest.mark.parametrize('extensions', (5, {1: '.x'}, {'a1': 5}))
def test_format_plugin_preferred_extensions_invalid(extensions: Any) -> None:
    '''The option MUST be a mapping of strings to strings.'''
    with pytest.raises(TypeError, match='preferred'):
        FormatPluginConfig(preferred_extensions=extensions)


def _conversion_plugin(
    monkeypatch: pytest.MonkeyPatch, registry: _ListRegistry, *, config: type | None = None,
) -> type[FormatPlugin[Any]]:
    '''Return a plugin that provides the formats `a1`, which has conversion options, `a2`, without a converter, and `a3`, without sources.'''
    first, second, third = _id_formats(monkeypatch, '_frit_test_formats_a', 'a1', 'a2', 'a3')
    first.META.converter = ROMConverter({'x': lambda *_: None}, {
        'level': ConversionOption(type=int, default=3, doc='Level.'),
        'codecs': ConversionOption(type=tuple, doc='Codecs.', choices=('p', 'q')),
    })
    second.META.converter = None
    third.META.converter = ROMConverter()
    plugin = format_plugin(
        'test', module=_MODNAME, name='Test Formats', kind=PluginKind.ROM, registry=lambda: registry, modules=('_frit_test_formats_a',),
    )
    if config is not None:
        plugin.META = replace(plugin.META, config=config)
    return plugin


def test_conversion_defaults(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Configured conversion options MUST be returned for the formats of the loaded plugin of the active manager only.'''
    from frit.core.plugin import conversion_defaults

    plugin = _conversion_plugin(monkeypatch, _ListRegistry())
    _install_module(monkeypatch, {'test': plugin, 'kind': _KindPlugin})
    formats = sys.modules['_frit_test_formats_a'].FORMATS
    manager.load_plugin_module(_MODNAME, config={'test': {'conversion': {'a1': {'codecs': ['q', 'p'], 'level': 1}}}})

    with manager.activate():
        assert conversion_defaults(formats[0]) == {}
        manager.load_plugins(PluginKind.ROM)
        defaults = conversion_defaults(formats[0])
        assert isinstance(defaults, frozendict)
        assert defaults == {'codecs': ('q', 'p'), 'level': 1}
        assert conversion_defaults(formats[1]) == {}
        assert conversion_defaults(object()) == {}
        assert type(manager.format_provider(formats[2])) is plugin

    assert conversion_defaults(formats[0]) == {}


@dataclass(kw_only=True, frozen=True, slots=True)
class _ConversionConfig:
    '''Custom configuration for a format plugin, with a conversion option.'''
    conversion: frozendict[str, frozendict[str, int]] = frozendict()


def test_conversion_defaults_custom_config(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Configuration classes that do not inherit from FormatPluginConfig MUST also be able to hold conversion options.'''
    from frit.core.plugin import conversion_defaults

    _install_module(monkeypatch, {'test': _conversion_plugin(monkeypatch, _ListRegistry(), config=_ConversionConfig)})
    formats = sys.modules['_frit_test_formats_a'].FORMATS
    manager.load_plugin_module(_MODNAME, config={'test': {'conversion': {'a1': {'level': 1}}}})
    manager.load_plugins(PluginKind.ROM)

    with manager.activate():
        assert conversion_defaults(formats[0]) == {'level': 1}
        assert conversion_defaults(formats[1]) == {}


@pytest.mark.parametrize(('conversion', 'message'), (
    ({'zz': {}, 'b9': {}}, 'not provided by the plugin: b9, zz'),
    ({'a2': {}}, 'format a2, which other formats cannot be converted to'),
    ({'a3': {}}, 'format a3, which other formats cannot be converted to'),
    ({'a1': {'speed': 1}}, "format a1: Unknown conversion option 'speed'"),
    ({'a1': {'level': True}}, 'format a1: .* must be of type int'),
    ({'a1': {'codecs': ['z']}}, "format a1: Invalid value 'z'"),
))
def test_format_plugin_conversion_refused(monkeypatch: pytest.MonkeyPatch, conversion: Any, message: str) -> None:
    '''Options that are not valid MUST be refused, both when the configuration is checked and when the plugin is loaded.'''
    registry = _ListRegistry()
    config = FormatPluginConfig(conversion=conversion)
    plugin = _conversion_plugin(monkeypatch, registry)

    with pytest.raises(PluginException, match=message):
        validate_format_options(plugin, config)

    with pytest.raises(PluginException, match=message):
        plugin(config).plugin_load()

    assert registry.formats == []


def test_naming_plugin_conversion() -> None:
    '''Only ROM formats can be converted to with options, so other plugins MUST refuse them.'''
    from frit.core.file.naming import FRIT_PLUGINS

    plugin = cast('type[FormatPlugin[Any]]', FRIT_PLUGINS['nointro'])

    with pytest.raises(PluginException, match='only be given for ROM formats'):
        validate_format_options(plugin, FormatPluginConfig(conversion={'no-intro': {}}))


@pytest.mark.parametrize('conversion', (
    5, {1: {}}, {'a1': 5}, {'a1': {1: 1}}, {'a1': {'x': None}}, {'a1': {'x': 1.5}}, {'a1': {'x': b'p'}}, {'a1': {'x': ['p', 1]}},
))
def test_format_plugin_conversion_invalid(conversion: Any) -> None:
    '''The option MUST be a mapping of format IDs to mappings of option names to supported types of values.'''
    with pytest.raises(TypeError, match='conversion'):
        FormatPluginConfig(conversion=conversion)


@dataclass(kw_only=True, frozen=True, slots=True)
class _CustomFormatsConfig:
    '''Custom configuration for a format plugin, with a priorities option.'''
    priorities: Mapping[str, int] = frozendict()
    other: str = ''


@dataclass(kw_only=True, frozen=True, slots=True)
class _OtherFormatsConfig:
    '''Custom configuration for a format plugin, without a priorities option.'''
    other: str = ''


def test_format_plugin_custom_config_priorities(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Format plugins with their own configuration MUST use its priorities field, and MUST NOT need one.'''
    registry = _ListRegistry()

    class _Custom(
        FormatPlugin[_CustomFormatsConfig], name='Custom', config=_CustomFormatsConfig, kind=PluginKind.PATCH, registry=lambda: registry,
        modules=('_frit_test_formats_custom',),
    ):
        __slots__ = ()

    class _NoPriority(
        FormatPlugin[_OtherFormatsConfig], name='No Priority', config=_OtherFormatsConfig, kind=PluginKind.PATCH,
        registry=lambda: registry, modules=('_frit_test_formats_custom',),
    ):
        __slots__ = ()

    assert _Custom.META.config is _CustomFormatsConfig
    _id_formats(monkeypatch, '_frit_test_formats_custom', 'c1', 'c2')
    _Custom(_CustomFormatsConfig(priorities={'c2': 7})).plugin_load()
    _NoPriority(_OtherFormatsConfig()).plugin_load()

    assert registry.priorities == [None, 7, None, None]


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

    assert set(registry.formats) == {'a1', 'a2'}

    good.plugin_unload()

    assert registry.formats == []

    bad = format_plugin(
        'bad', module=_MODNAME, name='Bad', kind=PluginKind.PATCH, registry=lambda: registry, modules=('_frit_test_formats_fail',),
    )(None)

    with pytest.raises(RuntimeError):
        bad.plugin_load()

    assert registry.formats == []


_DEPMOD: Final = '_frit_test_plugins_dep'


@dataclass(kw_only=True, frozen=True, slots=True)
class _DepConfig:
    '''Configuration for plugins created by _dep().'''
    events: list[tuple[str, str]]
    pid: str
    rom: bool = True
    fail_load: bool = False
    fail_unload: bool = False
    fail_init: bool = False
    value: int = 0


class _DepBase(FritPlugin[_DepConfig]):
    '''Base class for plugins created by _dep(), which record their lifecycle events.'''
    __slots__ = ()

    def __init__(self: Self, config: _DepConfig) -> None:
        if config.fail_init:
            raise PluginUnavailable('not available')

        super().__init__(config)
        config.events.append(('init', config.pid))

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        return self.config.rom

    def plugin_load(self: Self) -> None:
        self.config.events.append(('load', self.config.pid))

        if self.config.fail_load:
            raise RuntimeError('load failed')

    def plugin_unload(self: Self) -> None:
        self.config.events.append(('unload', self.config.pid))

        if self.config.fail_unload:
            raise RuntimeError('unload failed')


def _ref(spec: str) -> PluginRef:
    '''Parse a plugin reference written as `module:plugin_id`, or just `plugin_id` for the main test module.'''
    module, _, pid = spec.rpartition(':')
    return PluginRef(module=module or _MODNAME, plugin_id=pid)


def _dep(*requires: str, base: type[_DepBase] = _DepBase) -> type[_DepBase]:
    '''Create a plugin class requiring the given plugins, written as for _ref().'''
    return cast(type[_DepBase], type(
        '_Dep', (base,), {'__slots__': ()}, name='Dep', config=_DepConfig, requires=tuple(map(_ref, requires)),
    ))


def _deps(events: list[tuple[str, str]], *pids: str, **extra: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    '''Build the configuration for plugins created by _dep().'''
    return {pid: {'events': events, 'pid': pid, **extra.get(pid, {})} for pid in pids}


def _state(manager: PluginManager, spec: str) -> PluginState:
    '''Return the state of a plugin, written as for _ref().'''
    ref = _ref(spec)
    return next(i.state for i in manager.plugins() if i.module == ref.module and i.plugin_id == ref.plugin_id)


def _info(manager: PluginManager, spec: str) -> PluginInfo:
    '''Return the information about a plugin, written as for _ref().'''
    ref = _ref(spec)
    return next(i for i in manager.plugins() if i.module == ref.module and i.plugin_id == ref.plugin_id)


def test_plugin_ref_str() -> None:
    '''PluginRef MUST be shown as the module name and plugin ID.'''
    assert str(PluginRef(module='a.b', plugin_id='c')) == 'a.b:c'


@pytest.mark.parametrize('params', (
    pytest.param({'requires': (_ref('a'),)}, id='unnamed'),
    pytest.param({'name': 'X', 'requires': ('a',)}, id='not-ref'),
    pytest.param({'name': 'X', 'requires': (PluginRef(module='', plugin_id='a'),)}, id='empty-module'),
    pytest.param({'name': 'X', 'requires': (PluginRef(module='m', plugin_id='a b'),)}, id='bad-id'),
    pytest.param({'name': 'X', 'requires': (PluginRef(module=cast(str, 1), plugin_id='a'),)}, id='module-type'),
    pytest.param({'name': 'X', 'requires': (_ref('a'), _ref('a'))}, id='duplicate'),
))
def test_requires_invalid(params: dict[str, Any]) -> None:
    '''Invalid dependency declarations MUST be rejected when the class is defined.'''
    with pytest.raises(PluginException):
        type('_Invalid', (_GoodPlugin,), {'__slots__': ()}, **params)


def test_requires_self(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A plugin requiring itself MUST be rejected when its module is loaded.'''
    _install_module(monkeypatch, {'a': _dep('a')})

    with pytest.raises(PluginException, match='requires itself'):
        manager.load_plugin_module(_MODNAME)


def test_format_plugin_requires() -> None:
    '''format_plugin() MUST pass on the dependencies of the plugin.'''
    plugin_cls = format_plugin(
        'test', module=_MODNAME, name='Test', kind=PluginKind.ROM, registry=lambda: _REGISTRY, modules=('x',), requires=(_ref('a'),),
    )

    assert plugin_cls.META.requires == (_ref('a'),)


def test_dependencies_loaded_first(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Required plugins MUST be loaded before the plugins requiring them, across modules and whatever kinds they provide.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep('b', f'{_DEPMOD}:c'), 'b': _dep(f'{_DEPMOD}:c')})
    _install_module(monkeypatch, {'c': _dep()}, _DEPMOD)
    manager.load_plugin_module(_DEPMOD, config=_deps(events, 'c', c={'rom': False}))
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', b={'rom': False}))
    events.clear()

    manager.load_plugins(PluginKind.ROM)

    assert events == [('load', 'c'), ('load', 'b'), ('load', 'a')]
    assert _info(manager, 'a').requires == (_ref('b'), _ref(f'{_DEPMOD}:c'))
    assert _info(manager, f'{_DEPMOD}:c').required_by == (_ref('a'), _ref('b'))


def test_dependency_module_default(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''The module of a required plugin MUST be loaded without configuration if it is a default module.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep(f'{_DEPMOD}:c')})
    _install_module(monkeypatch, {'c': _GoodPlugin}, _DEPMOD)
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a'))
    manager.add_default_module(_DEPMOD)

    manager.reload_plugin(_MODNAME, 'a')

    assert _state(manager, 'a') is PluginState.LOADED
    assert _state(manager, f'{_DEPMOD}:c') is PluginState.LOADED


def test_dependency_module_advertised(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''The module of a required plugin MUST be loaded if it is advertised by an installed distribution.'''
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(export_module, 'discover_plugin_modules', lambda: (_DEPMOD,))
    _install_module(monkeypatch, {'a': _dep(f'{_DEPMOD}:c')})
    _install_module(monkeypatch, {'c': _GoodPlugin}, _DEPMOD)
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a'))

    manager.load_plugins(PluginKind.ROM)

    assert _state(manager, 'a') is PluginState.LOADED
    assert _state(manager, f'{_DEPMOD}:c') is PluginState.LOADED


def test_dependency_module_unknown(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A plugin requiring a plugin from a module that is neither loaded, default, nor advertised MUST be BLOCKED until the module loads.'''
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(export_module, 'discover_plugin_modules', lambda: ())
    _install_module(monkeypatch, {'a': _dep(f'{_DEPMOD}:c')})
    _install_module(monkeypatch, {'c': _GoodPlugin}, _DEPMOD)
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a'))

    manager.load_plugins(PluginKind.ROM)

    assert _state(manager, 'a') is PluginState.BLOCKED
    assert _info(manager, 'a').blocked_on == (_ref(f'{_DEPMOD}:c'),)
    assert _DEPMOD not in {m.module for m in manager.modules()}

    manager.load_plugin_module(_DEPMOD)

    assert _state(manager, 'a') is PluginState.UNLOADED
    assert _info(manager, 'a').blocked_on == ()

    manager.load_plugins(PluginKind.ROM)

    assert _state(manager, 'a') is PluginState.LOADED


def test_dependency_module_disabled(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A plugin requiring a plugin from a disabled module MUST be BLOCKED until the module is enabled.'''
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(export_module, 'discover_plugin_modules', lambda: (_DEPMOD,))
    _install_module(monkeypatch, {'a': _dep(f'{_DEPMOD}:c')})
    _install_module(monkeypatch, {'c': _GoodPlugin}, _DEPMOD)
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a'))
    manager.disable_module(_DEPMOD)

    manager.load_plugins(PluginKind.ROM)

    assert _state(manager, 'a') is PluginState.BLOCKED

    manager.enable_module(_DEPMOD)

    assert _state(manager, 'a') is PluginState.UNLOADED


def test_dependency_module_fails(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A required plugin whose module fails to load MUST leave the plugin BLOCKED, without disabling the module.'''
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(export_module, 'discover_plugin_modules', lambda: (_DEPMOD,))
    _install_module(monkeypatch, {'a': _dep(f'{_DEPMOD}:c')})
    _install_module(monkeypatch, {'c': _GoodPlugin}, _DEPMOD, api_version=0)
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a'))

    with pytest.warns(PluginWarning, match=_DEPMOD):
        manager.load_plugins(PluginKind.ROM)

    assert _state(manager, 'a') is PluginState.BLOCKED
    assert _DEPMOD not in manager._disabled


def test_dependency_missing(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A plugin requiring a plugin that its module does not provide MUST be FAILED.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep('missing')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a'))

    manager.load_plugins(PluginKind.ROM)

    assert _state(manager, 'a') is PluginState.FAILED
    assert events == [('init', 'a')]


@pytest.mark.parametrize('extra, exclude', (
    pytest.param({'b': {'fail_load': True}}, (), id='failed'),
    pytest.param({'b': {'fail_init': True}}, (), id='unavailable'),
    pytest.param({}, ('b',), id='excluded'),
))
def test_dependency_unavailable(
    monkeypatch: pytest.MonkeyPatch, manager: PluginManager, extra: dict[str, Mapping[str, object]], exclude: tuple[str, ...],
) -> None:
    '''A plugin requiring a plugin that failed, was excluded, or could not be initialized MUST be BLOCKED.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep('b'), 'b': _dep(), 'c': _dep('a')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', 'c', **extra), exclude=exclude)

    manager.load_plugins(PluginKind.ROM)

    assert _state(manager, 'a') is PluginState.BLOCKED
    assert _state(manager, 'c') is PluginState.BLOCKED
    assert _info(manager, 'a').blocked_on == (_ref('b'),)
    assert _info(manager, 'c').blocked_on == (_ref('a'),)
    assert ('load', 'a') not in events


def test_dependency_cycle(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Plugins in a dependency cycle MUST be FAILED, and plugins requiring them MUST be BLOCKED.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'c': _dep('a'), 'a': _dep('b'), 'b': _dep('a')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', 'c'))

    with pytest.warns(PluginWarning) as caught:
        manager.load_plugins(PluginKind.ROM)

    assert _state(manager, 'a') is PluginState.FAILED
    assert _state(manager, 'b') is PluginState.FAILED
    assert _state(manager, 'c') is PluginState.BLOCKED
    assert ('load', 'a') not in events
    assert f'Plugin dependency cycle: {_MODNAME}:a -> {_MODNAME}:b -> {_MODNAME}:a' in [str(x.message) for x in caught]


class _DeferringPlugin(_DepBase, name='Deferring', config=_DepConfig):
    '''ROM plugin that loads patch plugins from plugin_load().'''
    __slots__ = ()

    MANAGER: PluginManager | None = None

    def plugin_load(self: Self) -> None:
        super().plugin_load()
        assert self.MANAGER is not None
        self.MANAGER.load_plugins(PluginKind.PATCH)


class _PatchDep(_DepBase, name='Patch', config=_DepConfig, requires=(_ref('a'),)):
    '''Patch plugin requiring plugin a.'''
    __slots__ = ()

    @property
    def plugin_provides_patch_formats(self: Self) -> bool:
        return True


def test_dependency_still_loading(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A plugin requiring a plugin that is still loading MUST be left UNLOADED, and be loaded by a later call.'''
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(_DeferringPlugin, 'MANAGER', manager)
    _install_module(monkeypatch, {'a': _DeferringPlugin, 'b': _PatchDep})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', b={'rom': False}))

    manager.load_plugins(PluginKind.ROM)

    assert _state(manager, 'a') is PluginState.LOADED
    assert _state(manager, 'b') is PluginState.UNLOADED

    manager.load_plugins(PluginKind.PATCH)

    assert _state(manager, 'b') is PluginState.LOADED


def test_unload_cascades(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Unloading a plugin MUST unload the plugins requiring it first, which MUST get new BLOCKED instances.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep(), 'b': _dep('a'), 'c': _dep('b'), 'd': _dep('a'), 'e': _dep('a')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', 'c', 'd', 'e', d={'rom': False}, e={'fail_load': True}))
    manager.load_plugins(PluginKind.ROM)
    events.clear()

    manager.unload_plugin(_MODNAME, 'a')

    assert events == [('unload', 'c'), ('unload', 'b'), ('unload', 'a'), ('init', 'b'), ('init', 'c')]
    assert _state(manager, 'a') is PluginState.REMOVED
    assert _info(manager, 'a').config is None
    assert {pid: _state(manager, pid) for pid in 'bcde'} == {
        'b': PluginState.BLOCKED, 'c': PluginState.BLOCKED, 'd': PluginState.BLOCKED, 'e': PluginState.FAILED,
    }
    assert _info(manager, 'c').blocked_on == (_ref('b'),)

    manager.unload_plugin(_MODNAME, 'a')

    assert _state(manager, 'a') is PluginState.REMOVED


def test_unload_unknown(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Unloading a plugin of a module that is not loaded, or that the module does not provide, MUST raise PluginException.'''
    _install_module(monkeypatch, {'good': _GoodPlugin})

    with pytest.raises(PluginException, match='is not loaded'):
        manager.unload_plugin(_MODNAME, 'good')

    manager.load_plugin_module(_MODNAME)

    with pytest.raises(PluginException, match='does not provide'):
        manager.unload_plugin(_MODNAME, 'missing')


def test_reload_loads_immediately(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Reloading MUST load the new instance immediately with its new configuration, and reload loaded dependents immediately.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep(), 'b': _dep('a'), 'c': _dep('a')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', 'c', c={'rom': False}))
    manager.load_plugins(PluginKind.ROM)
    events.clear()

    manager.reload_plugin(_MODNAME, 'a', {'events': events, 'pid': 'a', 'value': 1})

    assert events == [('unload', 'b'), ('unload', 'a'), ('init', 'b'), ('init', 'a'), ('load', 'a'), ('load', 'b')]
    assert _info(manager, 'a').config == _DepConfig(events=events, pid='a', value=1)
    assert {pid: _state(manager, pid) for pid in 'abc'} == {'a': PluginState.LOADED, 'b': PluginState.LOADED, 'c': PluginState.UNLOADED}

    events.clear()
    manager.reload_plugin(_MODNAME, 'a')

    assert _info(manager, 'a').config == _DepConfig(events=events, pid='a', value=1)


def test_reload_batch(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Reloading several plugins MUST unload and load each affected plugin once.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep(), 'b': _dep('a')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b'))
    manager.load_plugins(PluginKind.ROM)
    events.clear()

    manager.reload_plugins({(_MODNAME, 'b'): KEEP, (_MODNAME, 'a'): KEEP})

    assert events == [('unload', 'b'), ('unload', 'a'), ('init', 'b'), ('init', 'a'), ('load', 'a'), ('load', 'b')]


def test_reload_failures(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Reload failures MUST be raised together once every plugin has been handled, leaving the plugins FAILED or BLOCKED.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep(), 'b': _dep('a'), 'c': _dep(), 'd': _dep(), 'e': _dep()})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', 'c', 'd', 'e'))
    manager.load_plugins(PluginKind.ROM)

    with pytest.raises(PluginException) as caught:
        manager.reload_plugins({
            (_MODNAME, 'a'): {'unknown': 1},
            (_MODNAME, 'c'): {'events': events, 'pid': 'c', 'fail_load': True},
            (_MODNAME, 'd'): {'events': events, 'pid': 'd', 'fail_init': True},
            (_MODNAME, 'e'): KEEP,
        })

    message = str(caught.value)
    assert f'{_MODNAME}:a:' in message and f'{_MODNAME}:c: failed' in message and f'{_MODNAME}:d:' in message
    assert f'{_MODNAME}:e' not in message
    assert {pid: _state(manager, pid) for pid in 'abcde'} == {
        'a': PluginState.FAILED, 'b': PluginState.BLOCKED, 'c': PluginState.FAILED, 'd': PluginState.FAILED, 'e': PluginState.LOADED,
    }

    manager.reload_plugin(_MODNAME, 'a', {'events': events, 'pid': 'a'})

    assert _state(manager, 'a') is PluginState.LOADED
    assert _state(manager, 'b') is PluginState.LOADED


def test_reload_blocked(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Reloading a plugin that cannot load because a plugin it requires is unavailable MUST raise PluginException.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep('b'), 'b': _dep()})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a'), exclude=('b',))

    with pytest.raises(PluginException, match='blocked'):
        manager.reload_plugin(_MODNAME, 'a')

    manager.reload_plugin(_MODNAME, 'b', {'events': events, 'pid': 'b'})

    assert _state(manager, 'a') is PluginState.LOADED


def test_reload_unknown(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Reloading a plugin that does not exist MUST raise PluginException without changing anything.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep()})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a'))
    manager.load_plugins(PluginKind.ROM)
    events.clear()

    with pytest.raises(PluginException):
        manager.reload_plugins({(_MODNAME, 'a'): KEEP, (_MODNAME, 'missing'): KEEP})

    assert events == []


class _InitOncePlugin(_DepBase, name='Init Once', config=_DepConfig, requires=(_ref('a'),)):
    '''Plugin requiring plugin a, which can only be initialized once.'''
    __slots__ = ()

    COUNT: ClassVar[list[int]] = [0]

    def __init__(self: Self, config: _DepConfig) -> None:
        self.COUNT[0] += 1

        if self.COUNT[0] > 1:
            raise RuntimeError('initialized twice')

        super().__init__(config)


def test_cascade_reinit_fails(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A plugin that cannot be initialized again after a plugin it requires is unloaded MUST be FAILED.'''
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(_InitOncePlugin, 'COUNT', [0])
    _install_module(monkeypatch, {'a': _dep(), 'b': _InitOncePlugin})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b'))
    manager.load_plugins(PluginKind.ROM)

    manager.unload_plugin(_MODNAME, 'a')

    assert _state(manager, 'b') is PluginState.FAILED
    assert _info(manager, 'b').config is None


def test_unload_module(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Unloading a module MUST unload its plugins and those requiring them, and forget it.'''
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(export_module, 'discover_plugin_modules', lambda: (_DEPMOD,))
    _install_module(monkeypatch, {'a': _dep(f'{_DEPMOD}:c')})
    _install_module(monkeypatch, {'c': _dep(), 'd': _dep()}, _DEPMOD)
    manager.load_plugin_module(_DEPMOD, config=_deps(events, 'c', 'd'))
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a'))
    manager.load_plugins(PluginKind.ROM)
    events.clear()

    manager.unload_plugin_module(_DEPMOD)

    assert events == [('unload', 'a'), ('unload', 'd'), ('unload', 'c'), ('init', 'a')]
    assert manager.modules() == (PluginModuleInfo(module=_MODNAME, name='Test Plugins', version='1.0'),)
    assert [i.plugin_id for i in manager.plugins()] == ['a']

    with pytest.raises(PluginException, match='is not loaded'):
        manager.unload_plugin_module(_DEPMOD)

    # The module is advertised, so the blocked plugin is loaded again as soon as it is retried, loading the module without configuration.
    assert _state(manager, 'a') is PluginState.BLOCKED

    _install_module(monkeypatch, {'c': _GoodPlugin}, _DEPMOD)
    manager.refresh_advertised_modules()

    assert _state(manager, 'a') is PluginState.LOADED
    assert _state(manager, f'{_DEPMOD}:c') is PluginState.LOADED

    manager.unload_plugin_module(_DEPMOD, disable=True)
    manager.unload_plugin_module(_DEPMOD, disable=True)
    manager.refresh_advertised_modules()

    assert _state(manager, 'a') is PluginState.BLOCKED

    with pytest.raises(PluginException, match='is disabled'):
        manager.load_plugin_module(_DEPMOD)


def test_reload_module(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Reloading a module MUST load its plugins with the new arguments immediately, and reload plugins requiring them that were loaded.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep(f'{_DEPMOD}:c')})
    _install_module(monkeypatch, {'c': _dep(), 'd': _dep()}, _DEPMOD)
    manager.reload_plugin_module(_DEPMOD, config=_deps(events, 'c', 'd'))
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a'))
    manager.load_plugins(PluginKind.ROM)
    events.clear()

    manager.reload_plugin_module(_DEPMOD, config=_deps(events, 'c', c={'value': 2}), exclude=('d',))

    assert events == [('unload', 'a'), ('unload', 'd'), ('unload', 'c'), ('init', 'a'), ('init', 'c'), ('load', 'c'), ('load', 'a')]
    assert _info(manager, f'{_DEPMOD}:c').config == _DepConfig(events=events, pid='c', value=2)
    assert [i.plugin_id for i in manager.plugins() if i.module == _DEPMOD] == ['c']


def test_blocked_by_default_module(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Adding the module of a required plugin as a default module MUST unblock the plugin.'''
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(export_module, 'discover_plugin_modules', lambda: ())
    _install_module(monkeypatch, {'a': _dep(f'{_DEPMOD}:c')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a'))
    manager.load_plugins(PluginKind.ROM)

    manager.add_default_module(_DEPMOD)
    manager.add_default_module(_DEPMOD)

    assert _state(manager, 'a') is PluginState.UNLOADED


class _UnloadingPlugin(_DepBase, name='Unloading', config=_DepConfig):
    '''Plugin that tries to unload another plugin from its hooks.'''
    __slots__ = ()

    MANAGER: PluginManager | None = None
    ERRORS: list[Exception] = []

    def _try(self: Self) -> None:
        assert self.MANAGER is not None

        for call in (
            lambda: self.MANAGER.unload_plugin(_MODNAME, 'b'),
            lambda: self.MANAGER.reload_plugin(_MODNAME, 'b'),
            lambda: self.MANAGER.unload_plugin_module(_MODNAME),
            lambda: self.MANAGER.reload_plugin_module(_MODNAME),
            lambda: self.MANAGER.refresh_advertised_modules(),
        ):
            try:
                call()
            except PluginException as e:
                self.ERRORS.append(e)

    def plugin_load(self: Self) -> None:
        super().plugin_load()
        self._try()

    def plugin_unload(self: Self) -> None:
        super().plugin_unload()
        self._try()


def test_unload_from_hook(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Unloading or reloading plugins from a plugin hook MUST raise PluginException.'''
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(_UnloadingPlugin, 'MANAGER', manager)
    monkeypatch.setattr(_UnloadingPlugin, 'ERRORS', [])
    _install_module(monkeypatch, {'a': _UnloadingPlugin, 'b': _dep()})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b'))
    manager.load_plugins(PluginKind.ROM)
    manager.unload_plugin(_MODNAME, 'a')

    assert len(_UnloadingPlugin.ERRORS) == 10
    assert all('plugin_load() or plugin_unload()' in str(e) for e in _UnloadingPlugin.ERRORS)
    assert _state(manager, 'b') is PluginState.LOADED


class _CleanupRegistry:
    '''Tracked registry recording the owners it was asked to unregister formats for.'''
    __slots__ = ('__weakref__', 'fail', 'owners')

    def __init__(self: Self, fail: bool = False) -> None:
        self.fail = fail
        self.owners: list[object] = []

    def unregister_owner(self: Self, owner: object, /) -> tuple[str, ...]:
        self.owners.append(owner)

        if self.fail:
            raise RuntimeError('cleanup failed')

        return ()


def test_tracked_registry_cleanup(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Tracked registries MUST be cleaned up after plugins that fail to load or are unloaded, even if plugin_unload() raises.'''
    events: list[tuple[str, str]] = []
    registry, failing, dropped, untracked = _CleanupRegistry(), _CleanupRegistry(fail=True), _CleanupRegistry(), _CleanupRegistry()

    for reg in (registry, failing, dropped, untracked):
        manager.track_registry(reg)

    manager.untrack_registry(untracked)
    manager.untrack_registry(untracked)
    del dropped
    gc.collect()
    _install_module(monkeypatch, {'a': _dep(), 'b': _dep()})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', a={'fail_load': True}, b={'fail_unload': True}))

    with pytest.warns(PluginWarning, match='Exception encountered while loading plugin a'):
        manager.load_plugins(PluginKind.ROM)

    failed = _plugin(manager, 'a', _DepBase)
    unloaded = _plugin(manager, 'b', _DepBase)

    with pytest.warns(PluginWarning) as caught:
        manager.unload_plugin(_MODNAME, 'b')

    assert registry.owners == [failed, unloaded]
    assert failing.owners == [failed, unloaded]
    assert untracked.owners == []
    assert len(manager._registries) == 2
    messages = [str(x.message) for x in caught]
    assert len(messages) == 2
    assert messages[0].startswith('Exception encountered while unloading plugin b')
    assert messages[1].startswith('Exception encountered while unregistering the formats of plugin Dep')


def test_warnings_as_errors(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Operations MUST be completed before a warning is raised as an error, which MUST keep the original exception.'''
    events: list[tuple[str, str]] = []
    failing, registry = _CleanupRegistry(fail=True), _CleanupRegistry()
    manager.track_registry(failing)
    manager.track_registry(registry)
    _install_module(monkeypatch, {'a': _dep(), 'b': _dep('a')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', a={'fail_unload': True}))
    manager.load_plugins(PluginKind.ROM)
    unloaded = _plugin(manager, 'a', _DepBase)

    with warnings.catch_warnings():
        warnings.simplefilter('error', PluginWarning)

        with pytest.raises(PluginWarning, match='unregistering the formats of plugin Dep') as raised:
            manager.unload_plugin(_MODNAME, 'a')

    assert isinstance(raised.value.__cause__, Exception)
    assert raised.value.__cause__.__traceback__ is not None
    assert _state(manager, 'a') is PluginState.REMOVED
    assert _state(manager, 'b') is PluginState.BLOCKED
    assert registry.owners[-1] is unloaded

    # The warnings were emitted, and are not emitted again by a later operation.
    with warnings.catch_warnings():
        warnings.simplefilter('error', PluginWarning)
        manager.load_plugins(PluginKind.ROM)


def test_warnings_as_errors_with_failure(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Warnings raised as errors MUST NOT replace the exception of a failed operation, and MUST be added to it as notes.'''
    with warnings.catch_warnings():
        warnings.simplefilter('error', PluginWarning)

        with pytest.raises(PluginException, match='original') as raised:
            with manager._operation():
                manager._report('first')
                manager._report('second')
                raise PluginException('original')

        assert raised.value.__notes__ == ['PluginWarning: first', 'PluginWarning: second']

        def settle(self: PluginManager) -> None:
            raise PluginWarning('settling')

        monkeypatch.setattr(PluginManager, '_settle', settle)

        for block in (manager._locked, manager._operation):
            with pytest.raises(PluginException, match='original') as raised:
                with block():
                    raise PluginException('original')

            assert raised.value.__notes__ == ['PluginWarning: settling']

            with pytest.raises(PluginWarning, match='settling'):
                with block():
                    pass

        def fail(self: PluginManager) -> None:
            raise RuntimeError('settling failed')

        monkeypatch.setattr(PluginManager, '_settle', fail)

        with pytest.raises(RuntimeError, match='settling failed') as failed:
            with manager._operation():
                manager._report('first')

        assert failed.value.__notes__ == ['PluginWarning: first']


@pytest.mark.parametrize('failing', (True, False), ids=('failed', 'reloaded'))
def test_reload_warnings_as_errors(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, failing: bool) -> None:
    '''A failed reload MUST raise PluginReloadError even if a warning was raised as an error, which is raised if nothing else failed.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep()})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', a={'fail_unload': True}))
    manager.load_plugins(PluginKind.ROM)
    changes = {(_MODNAME, 'a'): _deps(events, 'a', a={'fail_load': failing})['a']}

    with warnings.catch_warnings():
        warnings.simplefilter('error', PluginWarning)

        with pytest.raises(PluginReloadError if failing else PluginWarning) as raised:
            manager.reload_plugins(changes)

    if failing:
        assert isinstance(raised.value.__context__, PluginWarning)

    assert _state(manager, 'a') is (PluginState.FAILED if failing else PluginState.LOADED)


def test_shutdown_failure_logged(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''Failures while the manager is shut down MUST be logged with their traceback instead of causing a warning.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep()})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', a={'fail_unload': True}))
    manager.load_plugins(PluginKind.ROM)

    with warnings.catch_warnings():
        warnings.simplefilter('error', PluginWarning)
        manager.shutdown()

    assert [record.levelname for record in caplog.records] == ['ERROR']
    assert 'Exception encountered while unloading plugin a' in caplog.text
    assert 'Traceback (most recent call last)' in caplog.text


def test_shutdown_after_unload(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Shutdown MUST only unload plugins that are still loaded, in reverse load order.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep(), 'b': _dep(), 'c': _dep()})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', 'c'))
    manager.load_plugins(PluginKind.ROM)
    manager.unload_plugin(_MODNAME, 'b')
    manager.reload_plugin(_MODNAME, 'a')
    events.clear()

    manager.shutdown()

    assert events == [('unload', 'a'), ('unload', 'c')]

    for call in (
        lambda: manager.unload_plugin(_MODNAME, 'a'),
        lambda: manager.reload_plugin(_MODNAME, 'a'),
        lambda: manager.unload_plugin_module(_MODNAME),
        lambda: manager.reload_plugin_module(_MODNAME),
    ):
        with pytest.raises(PluginException, match='shut down'):
            call()


def test_unload_module_functions(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The module-level unload and reload functions MUST operate on PLUGIN_MANAGER.'''
    events: list[tuple[str, str]] = []
    default = PluginManager()
    monkeypatch.setattr(export_module, 'PLUGIN_MANAGER', default)
    _install_module(monkeypatch, {'a': _dep(), 'b': _dep()})
    export_module.reload_plugin_module(_MODNAME, config=_deps(events, 'a', 'b'))

    export_module.unload_plugin(_MODNAME, 'a')
    export_module.reload_plugins({(_MODNAME, 'b'): KEEP})

    assert _pids(default, PluginState.REMOVED) == {'a'}

    export_module.reload_plugin(_MODNAME, 'a')

    assert _pids(default, PluginState.LOADED) == {'a', 'b'}

    export_module.unload_plugin_module(_MODNAME)

    assert default.modules() == ()


def test_reload_dependent_order(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Dependents reloaded after a reload MUST each be loaded once, after the plugins they require, whatever order they were added in.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep(), 'c': _dep('b'), 'b': _dep('a')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', 'c'))
    manager.load_plugins(PluginKind.ROM)
    events.clear()

    manager.reload_plugin(_MODNAME, 'a')

    assert [e for e in events if e[0] == 'load'] == [('load', 'a'), ('load', 'b'), ('load', 'c')]


def test_reload_dependent_loaded_by_other(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A dependent queued to be loaded again that another dependent loads first MUST NOT be loaded twice.'''
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(_DeferringPlugin, 'MANAGER', manager)
    _install_module(monkeypatch, {'a': _dep(), 'b': _dep('a', base=_DeferringPlugin), 'c': _PatchDep})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'b', 'c', c={'rom': False}))
    manager.load_plugins(PluginKind.ROM)
    events.clear()

    manager.reload_plugin(_MODNAME, 'a')

    assert [e for e in events if e[0] == 'load'] == [('load', 'a'), ('load', 'b'), ('load', 'c')]
    assert _pids(manager, PluginState.LOADED) == {'a', 'b', 'c'}


def test_import_time_calls_do_not_deadlock(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''track_registry() and add_default_module() MUST NOT deadlock with an active load_plugin_module() holding _lock.'''
    from threading import Event, Thread

    import_entered = Event()
    other_done = Event()
    real_import = export_module.import_module
    dep_mod = f'{_MODNAME}_dep'

    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'dep': _dep()}, modname=dep_mod)
    _install_module(monkeypatch, {'a': _dep(), 'waiter': _dep(f'{dep_mod}:dep')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'a', 'waiter'))
    manager.load_plugins(PluginKind.ROM)
    assert _pids(manager, PluginState.BLOCKED) == {'waiter'}

    target_mod = f'{_MODNAME}_import_race'
    _install_module(monkeypatch, {'x': _dep()}, modname=target_mod)

    def blocking_import(name: str, package: str | None = None) -> ModuleType:
        if name == target_mod:
            import_entered.set()
            assert other_done.wait(timeout=5.0), 'Deadlock detected between import lock and PluginManager._lock'
        return real_import(name, package)

    monkeypatch.setattr(export_module, 'import_module', blocking_import)

    class _DummyRegistry:
        __slots__ = ('__weakref__',)

        def unregister_owner(self: Self, owner: object, /) -> tuple[str, ...]:
            return ()

    reg = _DummyRegistry()
    errors: list[BaseException] = []

    def importer() -> None:
        try:
            assert import_entered.wait(timeout=5.0)
            manager.track_registry(reg)
            manager.add_default_module(dep_mod)
            manager.untrack_registry(reg)
        except BaseException as exc:
            errors.append(exc)
        finally:
            other_done.set()

    thread = Thread(target=importer)
    thread.start()
    manager.load_plugin_module(target_mod, config=_deps(events, 'x'))
    thread.join(timeout=5.0)

    assert not thread.is_alive()
    assert errors == []
    assert dep_mod in manager.default_modules
    # The active operation drained _defaults_changed and unblocked waiter before returning.
    assert _pids(manager, PluginState.UNLOADED) >= {'waiter'}


@pytest.mark.parametrize('operation', ('module', 'default', 'format', 'disable'))
def test_module_initializer_can_read_registry_during_load(
    operation: str, manager: PluginManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A concurrent real import MUST be able to query manager state and a lazy registry.'''
    from threading import Event, Lock, Thread

    from frit.core.registry import ROMAutodetectionRegistry

    name = f'{_MODNAME}_initializer_{operation}'
    support = f'{name}_support'
    path = tmp_path / f'{name}.py'
    path.write_text(f'from {support} import initialize\ninitialize(globals())\n', encoding='utf-8')
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.delitem(sys.modules, name)
    registry = ROMAutodetectionRegistry(plugin_kind=PluginKind.ROM, plugin_manager=manager)
    format_registry = _ListRegistry()

    if operation == 'format':
        plugin = format_plugin(
            'test', module=_MODNAME, name='Test', kind=PluginKind.ROM, registry=lambda: format_registry, modules=(name,),
        )
        _install_module(monkeypatch, {'test': plugin})
        manager.load_plugin_module(_MODNAME)
    elif operation == 'default':
        manager.add_default_module(name)

    initializer_started = Event()
    manager_import_started = Event()
    import_lock = Lock()
    imports_started = 0
    loader_count = 2 if operation == 'module' else 1
    instances: list[_GoodPlugin] = []
    failed: list[BaseException] = []
    disabled: list[PluginException] = []
    real_import = export_module.import_module

    class _CountingPlugin(_GoodPlugin, name='Counting'):
        __slots__ = ()

        def __init__(self: Self, config: None) -> None:
            super().__init__(config)
            instances.append(self)

    def observed_import(modname: str, package: str | None = None) -> ModuleType:
        nonlocal imports_started
        if modname == name:
            with import_lock:
                imports_started += 1
                if imports_started == loader_count:
                    manager_import_started.set()
        return real_import(modname, package)

    def initialize(namespace: dict[str, object]) -> None:
        initializer_started.set()
        assert manager_import_started.wait(timeout=5)
        assert all(info.state is PluginState.UNLOADED for info in manager.plugins())
        assert not registry.formats
        if operation == 'disable':
            manager.disable_module(name)
        namespace.update(
            FORMATS=('format',),
            FRIT_PLUGIN_API_MIN_VERSION=PLUGIN_API_VERSION,
            FRIT_PLUGINS={'test': _CountingPlugin},
            FRIT_PLUGIN_VERSION='1.0',
            FRIT_PLUGIN_MODULE_NAME='Import test',
        )

    def load() -> None:
        try:
            if operation in ('default', 'format'):
                manager.load_plugins(PluginKind.ROM)
            else:
                manager.load_plugin_module(name)
        except PluginException as error:
            disabled.append(error)

    def run(fn: Callable[[], object]) -> None:
        try:
            fn()
        except BaseException as error:
            failed.append(error)

    support_module = ModuleType(support)
    vars(support_module)['initialize'] = initialize
    monkeypatch.setitem(sys.modules, support, support_module)
    monkeypatch.setattr(export_module, 'import_module', observed_import)
    importer = Thread(target=run, args=(lambda: import_module(name),), daemon=True)
    loaders = [Thread(target=run, args=(load,), daemon=True) for _ in range(loader_count)]
    importer.start()
    assert initializer_started.wait(timeout=5)
    for loader in loaders:
        loader.start()
    for thread in (importer, *loaders):
        thread.join(timeout=5)
        assert not thread.is_alive()

    assert failed == []
    if operation == 'disable':
        assert len(disabled) == 1 and 'disabled' in str(disabled[0])
        assert manager.modules() == ()
    else:
        assert disabled == []
        if operation == 'module':
            assert len(instances) == 1
            manager.load_plugins(PluginKind.ROM)
        assert _pids(manager, PluginState.LOADED) == {'test'}
    if operation == 'format':
        assert format_registry.formats == ['format']


def test_format_import_failure_does_not_register_partial_declarations(
    monkeypatch: pytest.MonkeyPatch, manager: PluginManager,
) -> None:
    '''Every format module MUST be prepared before the plugin registers formats.'''
    registry = _ListRegistry()
    _id_formats(monkeypatch, '_frit_test_formats_a', 'a')
    plugin = format_plugin(
        'test', module=_MODNAME, name='Test', kind=PluginKind.PATCH, registry=lambda: registry,
        modules=('_frit_test_formats_a', '_frit_test_formats_missing'),
    )
    _install_module(monkeypatch, {'test': plugin})
    manager.load_plugin_module(_MODNAME)
    manager.load_plugins(PluginKind.PATCH)
    assert _pids(manager, PluginState.FAILED) == {'test'}
    assert registry.formats == registry.priorities == []


@pytest.mark.parametrize('reload_module', (False, True))
def test_reload_prepares_loaded_format_dependents_before_unloading(
    reload_module: bool, monkeypatch: pytest.MonkeyPatch, manager: PluginManager,
) -> None:
    '''A reload MUST keep its old registrations active while the replacement is being prepared.'''
    registry = _ListRegistry()
    format_module = '_frit_test_reload_formats'
    _id_formats(monkeypatch, format_module, 'a')
    name = f'{_MODNAME}_format_dependent'
    plugin = format_plugin(
        'test', module=name, name='Test', kind=PluginKind.PATCH, registry=lambda: registry,
        modules=(format_module,), requires=(PluginRef(module=_MODNAME, plugin_id='root'),),
    )
    _install_module(monkeypatch, {'root': _GoodPlugin})
    _install_module(monkeypatch, {'test': plugin}, modname=name)
    manager.load_plugin_module(_MODNAME)
    manager.load_plugin_module(name)
    manager.load_plugins(PluginKind.PATCH)
    root = manager.loaded_plugin(_MODNAME, 'root')
    dependent = manager.loaded_plugin(name, 'test')
    assert root is not None and dependent is not None

    imports = []
    real_import = export_module.import_module

    def observe(modname: str) -> ModuleType:
        if modname == format_module:
            assert manager.loaded_plugin(_MODNAME, 'root') is root
            assert manager.loaded_plugin(name, 'test') is dependent
            assert registry.formats
            imports.append(modname)
        return real_import(modname)

    monkeypatch.setattr(export_module, 'import_module', observe)
    if reload_module:
        manager.reload_plugin_module(_MODNAME)
    else:
        manager.reload_plugin(_MODNAME, 'root')

    assert imports == [format_module]
    assert _pids(manager, PluginState.LOADED) == {'root', 'test'}
    assert manager.loaded_plugin(name, 'test') is not dependent
    assert len(registry.formats) == 1


def _blocked_waiter(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> str:
    '''Load a plugin that stays blocked until a module it requires is added as a default module, returning that module.'''
    dep_mod = f'{_MODNAME}_dep'
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'dep': _dep()}, modname=dep_mod)
    _install_module(monkeypatch, {'waiter': _dep(f'{dep_mod}:dep')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'waiter'))
    manager.load_plugins(PluginKind.ROM)
    assert _pids(manager, PluginState.BLOCKED) == {'waiter'}
    return dep_mod


def test_default_module_added_while_other_thread_holds_lock(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A default module added while another thread holds the lock MUST be processed once that thread releases it.'''
    from threading import Event, Thread

    dep_mod = _blocked_waiter(monkeypatch, manager)
    holding = Event()
    release = Event()

    def holder() -> None:
        # modules() and the other methods holding the lock without an operation release it the same way.
        with manager._locked():
            holding.set()
            assert release.wait(timeout=5.0)

    thread = Thread(target=holder)
    thread.start()
    assert holding.wait(timeout=5.0)
    manager.add_default_module(dep_mod)
    # The lock is held by the other thread, so the addition cannot be processed yet. Querying the plugin states would
    # wait for the lock, so the pending flag is checked instead.
    assert manager._defaults_changed
    release.set()
    thread.join(timeout=5.0)

    assert not thread.is_alive()
    assert 'waiter' not in _pids(manager, PluginState.BLOCKED)


def test_default_module_added_by_failing_operation(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A default module added during an operation that raises MUST still be processed once the operation ends.'''
    dep_mod = _blocked_waiter(monkeypatch, manager)

    with pytest.raises(RuntimeError, match='operation failed'):
        with manager._operation():
            manager.add_default_module(dep_mod)
            # The operation in progress defers processing the addition until it completes.
            assert _pids(manager, PluginState.BLOCKED) == {'waiter'}
            raise RuntimeError('operation failed')

    assert 'waiter' not in _pids(manager, PluginState.BLOCKED)


def test_settle_does_nothing_without_changes(manager: PluginManager) -> None:
    '''_settle() MUST return without taking the lock when no default modules were added.'''
    manager._settle()
    assert manager.modules() == ()


def test_loaded_plugin(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''loaded_plugin() MUST return the instance of a plugin only while it is LOADED, without loading it.'''
    _install_module(monkeypatch, {'good': _GoodPlugin, 'failing': _UnavailablePlugin})
    manager.load_plugin_module(_MODNAME)

    assert manager.loaded_plugin(_MODNAME, 'good') is None
    assert manager.loaded_plugin(_MODNAME, 'failing') is None
    assert manager.loaded_plugin('_frit_test_missing_module', 'good') is None
    assert _pids(manager, PluginState.UNLOADED) == {'good'}

    manager.load_plugins(PluginKind.ROM)
    assert manager.loaded_plugin(_MODNAME, 'good') is _plugin(manager, 'good', _GoodPlugin)

    manager.unload_plugin(_MODNAME, 'good')
    assert manager.loaded_plugin(_MODNAME, 'good') is None


def test_active_plugin_manager(manager: PluginManager) -> None:
    '''activate() MUST make a manager active in the current context only, until the block exits, and nest.'''
    from contextvars import Context, copy_context
    from threading import Thread

    from frit.core.plugin import active_plugin_manager

    other = PluginManager()
    seen: list[PluginManager] = []

    assert active_plugin_manager() is PLUGIN_MANAGER

    with manager.activate() as active:
        assert active is manager
        assert active_plugin_manager() is manager

        with other.activate():
            assert active_plugin_manager() is other

        assert active_plugin_manager() is manager

        thread = Thread(target=lambda: seen.append(active_plugin_manager()), context=Context())
        thread.start()
        thread.join()
        thread = Thread(target=lambda: seen.append(active_plugin_manager()), context=copy_context())
        thread.start()
        thread.join()

    assert seen == [PLUGIN_MANAGER, manager]
    assert active_plugin_manager() is PLUGIN_MANAGER

    with pytest.raises(RuntimeError, match='exit'), manager.activate():
        raise RuntimeError('exit')

    assert active_plugin_manager() is PLUGIN_MANAGER


def test_active_plugin_config(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''active_plugin_config() MUST return the configuration of a plugin loaded by the active manager, and None otherwise.'''
    from frit.core.plugin import active_plugin_config

    _install_module(monkeypatch, {'kind': _KindPlugin})
    manager.load_plugin_module(_MODNAME, config={'kind': {'kinds': (PluginKind.ROM,)}})

    with manager.activate():
        assert active_plugin_config(_MODNAME, 'kind') is None
        manager.load_plugins(PluginKind.ROM)
        config = active_plugin_config(_MODNAME, 'kind')
        assert isinstance(config, _KindConfig) and config.kinds == (PluginKind.ROM,)

    assert active_plugin_config(_MODNAME, 'kind') is None


def test_builtin_plugin_options(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Built-in plugin options MUST come from the plugins loaded by the active manager, and only while they are loaded.'''
    from frit.core.formats._plugin.chd import get_cd_options, get_dvd_options
    from frit.core.formats._plugin.psp import npdrm_keys
    from frit.core.formats._plugin.rvz import get_rvz_options
    from frit.core.formats._plugin.wii import wii_keys
    from frit.core.rom.optical.chd.cd import DEFAULT_CD_CODECS, DEFAULT_CD_HUNK_SIZE
    from frit.core.rom.optical.chd.dvd import DEFAULT_DVD_CODECS, DEFAULT_DVD_HUNK_SIZE
    from frit.core.rom.optical.rvz import RVZ_DEFAULT_CHUNK_SIZE, RVZ_DEFAULT_COMPRESSION, RVZCompression
    from tests.helpers import private_rom_plugin

    key = bytes(range(16))
    defaults = {
        'chd': ((DEFAULT_CD_CODECS, DEFAULT_CD_HUNK_SIZE), (DEFAULT_DVD_CODECS, DEFAULT_DVD_HUNK_SIZE)),
        'rvz': (RVZ_DEFAULT_COMPRESSION, RVZ_DEFAULT_CHUNK_SIZE),
    }
    observed = {
        'sony_ps2': lambda: (get_cd_options('sony_ps2'), get_dvd_options('sony_ps2')),
        'nintendo_gamecube': lambda: get_rvz_options('nintendo_gamecube'),
        'nintendo_wii': lambda: (get_rvz_options('nintendo_wii'), wii_keys()),
        'sony_psp': lambda: (get_dvd_options('sony_psp'), npdrm_keys()),
    }
    global_values = {pid: get() for pid, get in observed.items()}
    cases = (
        ('sony_ps2', {'chd_cd_compression': ['cdzl'], 'chd_dvd_compression': ['zstd']},
         ((('cdzl',), DEFAULT_CD_HUNK_SIZE), (('zstd',), DEFAULT_DVD_HUNK_SIZE)), defaults['chd']),
        ('nintendo_gamecube', {'rvz_compression': 'bzip2'}, (RVZCompression.BZIP2, RVZ_DEFAULT_CHUNK_SIZE), defaults['rvz']),
        ('nintendo_wii', {'rvz_block_size': 0x8000, 'vwii_common_key': key.hex()},
         ((RVZ_DEFAULT_COMPRESSION, 0x8000), (None, None, key)), (defaults['rvz'], (None, None, None))),
        ('sony_psp', {'chd_dvd_compression': ['zstd'], **dict.fromkeys(('kirk_38', 'kirk_39', 'kirk_63', 'amctrl_1cd4', 'amctrl_1ce4',
                                                                       'amctrl_1cf4'), key.hex())},
         ((('zstd',), DEFAULT_DVD_HUNK_SIZE), (key,) * 6), (defaults['chd'][1], None)),
    )

    for pid, config, configured, unloaded in cases:
        with private_rom_plugin(monkeypatch, pid) as manager:
            assert observed[pid]() == unloaded
            manager.reload_plugin('frit.core.formats', pid, config)
            assert observed[pid]() == configured
            manager.unload_plugin('frit.core.formats', pid)
            assert observed[pid]() == unloaded

    assert {pid: get() for pid, get in observed.items()} == global_values


@pytest.mark.parametrize(('plugin_id', 'options'), (
    ('nintendo_wii', ('wii_common_key', 'wii_korean_common_key', 'vwii_common_key')),
    ('sony_psp', ('kirk_38', 'kirk_39', 'kirk_63', 'amctrl_1cd4', 'amctrl_1ce4', 'amctrl_1cf4')),
))
def test_encryption_key_requirements(manager: PluginManager, plugin_id: str, options: tuple[str, ...]) -> None:
    '''Built-in Wii and PSP plugins MUST report exactly their encryption key options as requirements.'''
    manager.load_plugin_module('frit.core.formats', config={plugin_id: {options[0]: None}})
    info = next(info for info in manager.plugins() if info.plugin_id == plugin_id)

    assert info.config_requirements.keys() == set(options)
    assert info.config_requirements[options[0]].specified
    assert all(not info.config_requirements[option].specified for option in options[1:])


def test_psp_plugin_invalid_keys(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''Incomplete PSP NPDRM key material MUST be logged and ignored when the plugin is loaded.'''
    from frit.core.formats._plugin.psp import npdrm_keys
    from tests.helpers import private_rom_plugin

    with private_rom_plugin(monkeypatch, 'sony_psp', {'kirk_38': '00' * 16}):
        assert npdrm_keys() is None

    assert 'Invalid PSP NPDRM configuration' in caplog.text


def test_builtin_plugin_option_docs() -> None:
    '''Every option of every built-in plugin MUST be described for users with the `doc` of its dataclass field.'''
    configs = {
        plugin.META.config
        for modname in (*BUILTIN_MODULES, 'frit.core.dat.formats')
        for plugin in import_module(modname).FRIT_PLUGINS.values()
        if plugin.META.config is not None
    }
    assert FormatPluginConfig in configs
    for config in configs:
        for info in fields(config):
            assert info.doc, f'{config.__name__}.{info.name}'
            assert '`None`' not in info.doc, f'{config.__name__}.{info.name}'


def test_custom_meta() -> None:
    '''A base class MUST be able to choose the metadata class of its plugins, and pass on values for its fields.'''
    @dataclass(kw_only=True, frozen=True, slots=True)
    class _Meta(_PluginMeta):
        extra: int = 0

    class _Base(FritPlugin):
        __slots__ = ()

        def __init_subclass__(cls: type[Self], /, *, extra: int = 0, **kwargs: Any) -> None:
            super().__init_subclass__(meta=_Meta, extra=extra, **kwargs)

    class _Plain(FritPlugin, name='Plain'):
        __slots__ = ()

    class _Extended(_Base, name='Extended', extra=3):
        __slots__ = ()

    class _Default(_Base, name='Default'):
        __slots__ = ()

    assert type(_Plain.META) is _PluginMeta
    assert _Extended.META == _Meta(name='Extended', config=None, extra=3)
    assert cast('_Meta', _Default.META).extra == 0
    assert not hasattr(_Base, 'META')


def test_path_options() -> None:
    '''Plugin configuration fields holding paths MUST be marked with PATH_OPTION.'''
    from frit.core.dat.databases.nointro import NoIntroDatabaseConfig
    from frit.core.dat.plugin import DatabasePluginConfig
    from frit.core.formats._plugin.neosd import NeoSDConfig
    from frit.core.plugin import FormatPluginConfig, path_options

    assert path_options(DatabasePluginConfig) == {'state_dir', 'discover_paths'}
    assert path_options(NeoSDConfig) == {'layout_dat'}
    assert path_options(NoIntroDatabaseConfig) == {'state_dir', 'discover_paths', 'source_path'}
    assert path_options(FormatPluginConfig) == frozenset()
    assert path_options(int) == frozenset()


def test_default_dependency_added_during_operation_loads_chain_once(
    monkeypatch: pytest.MonkeyPatch, manager: PluginManager,
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    gate = Event()
    completed = Event()
    events: list[tuple[str, str]] = []
    dep_mod = f'{_MODNAME}_late_dependency'

    class Dependency(FritPlugin[None], name='Late dependency'):
        __slots__ = ()

        @property
        def plugin_provides_rom_formats(self: Self) -> bool:
            return True

        def plugin_load(self: Self) -> None:
            events.append(('load', 'root'))

    _install_module(monkeypatch, {'root': Dependency}, modname=dep_mod)
    _install_module(monkeypatch, {'leaf': _dep('middle'), 'middle': _dep(f'{dep_mod}:root')})
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'leaf', 'middle'))
    manager.load_plugins(PluginKind.ROM)
    assert _pids(manager, PluginState.BLOCKED) == {'middle', 'leaf'}

    def register() -> None:
        assert gate.wait(5)
        manager.add_default_module(dep_mod)
        completed.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        registered = pool.submit(register)
        with manager._operation():
            gate.set()
            assert completed.wait(5)
            assert _pids(manager, PluginState.BLOCKED) == {'middle', 'leaf'}
        registered.result(timeout=5)

    manager.load_plugins(PluginKind.ROM)
    manager.load_plugins(PluginKind.ROM)
    assert [entry for entry in events if entry[0] == 'load'] == [
        ('load', 'root'), ('load', 'middle'), ('load', 'leaf'),
    ]
    assert _pids(manager, PluginState.LOADED) == {'root', 'middle', 'leaf'}


def test_non_mapping_non_callable_frit_plugins_rejected(
    monkeypatch: pytest.MonkeyPatch, manager: PluginManager,
) -> None:
    '''A plugin module whose FRIT_PLUGINS is neither a mapping nor callable MUST raise PluginException.'''
    mod = ModuleType(f'{_MODNAME}_bad_attr')
    mod.FRIT_PLUGINS = 123  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, mod.__name__, mod)

    with pytest.raises(PluginException, match='is not a FRIT plugin module'):
        manager.load_plugin_module(mod.__name__)


def test_format_declarations_still_being_imported_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The checks of format options and FormatPlugin._register MUST raise if format declarations are still being imported.'''
    from frit.core.plugin import validate_format_priorities

    class _DummyFormatPlugin(
        FormatPlugin,
        name='Dummy Format',
        kind=PluginKind.ROM,
        registry=lambda: cast(Any, None),
        modules=('builtins',),
    ):
        __slots__ = ()

    monkeypatch.setattr(export_module, '_read_format_classes', lambda _plugin: None)
    with pytest.raises(PluginException, match='still being imported'):
        validate_format_priorities(_DummyFormatPlugin, FormatPluginConfig(priorities={'a': 1}))
    with pytest.raises(PluginException, match='still being imported'):
        validate_format_options(_DummyFormatPlugin, FormatPluginConfig(preferred_extensions={'a': '.x'}))

    monkeypatch.setattr(export_module, '_read_formats', lambda _cls: None)
    instance = _DummyFormatPlugin(FormatPluginConfig())
    with pytest.raises(PluginException, match='still being imported'):
        instance.plugin_load()


@pytest.mark.parametrize('error', (False, True))
def test_nested_load_plugin_module_deferred_and_error(
    monkeypatch: pytest.MonkeyPatch, manager: PluginManager, error: bool,
) -> None:
    '''Calling load_plugin_module inside a nested operation defers loading until the outer operation settles.'''
    good_mod = f'{_MODNAME}_deferred_good'
    bad_mod = f'{_MODNAME}_deferred_bad'
    _install_module(monkeypatch, {'good': _GoodPlugin}, modname=good_mod)

    bad_module = ModuleType(bad_mod)
    bad_module.FRIT_PLUGINS = 42  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, bad_mod, bad_module)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('error' if error else 'always', PluginWarning)

        with pytest.raises(PluginWarning) if error else nullcontext():
            with manager._operation():
                # Configuration for a plugin that does not exist causes a warning of its own.
                manager.load_plugin_module(good_mod, config={'missing': {}})
                manager.load_plugin_module(bad_mod)
                assert good_mod not in manager._modules

    assert good_mod in manager._modules
    assert bad_mod not in manager._modules
    messages = [str(x.message) for x in caught]
    assert len(messages) == (0 if error else 2)
    assert error or 'does not provide a plugin with ID "missing"' in messages[0]
    assert error or f'loading deferred plugin module {bad_mod}' in messages[1]


def test_deferred_dependency_module_and_reload_while_incomplete(
    monkeypatch: pytest.MonkeyPatch, manager: PluginManager,
) -> None:
    '''Plugins depending on a deferred module retry after it loads, and reload fails when declarations are incomplete.'''
    dep_mod = f'{_MODNAME}_deferred_dep'
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'dep': _GoodPlugin}, modname=dep_mod)
    _install_module(monkeypatch, {
        'consumer': _dep(f'{dep_mod}:dep'),
        'multi_missing': _dep(f'{_MODNAME}_unknown_a:p1', f'{_MODNAME}_unknown_b:p2'),
    })
    manager.load_plugin_module(_MODNAME, config=_deps(events, 'consumer', 'multi_missing'))

    with manager._operation():
        manager.load_plugin_module(dep_mod)
        manager.load_plugins(PluginKind.ROM)

    manager.load_plugins(PluginKind.ROM)
    assert _pids(manager, PluginState.LOADED) >= {'dep', 'consumer'}

    with manager._operation():
        monkeypatch.setattr(type(manager._prepared), 'complete', property(lambda _self: False))
        with pytest.raises(PluginException, match='Cannot reload plugins while their declarations are being imported'):
            manager.reload_plugins({(_MODNAME, 'consumer'): KEEP})
        with pytest.raises(PluginException, match='Cannot reload a plugin module while its declarations are being imported'):
            manager.reload_plugin_module(_MODNAME)


def test_generation(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''The generation MUST increase with every change to a module or plugin, and MUST NOT change when nothing does.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep(), 'b': _dep('a'), 'bad': _dep(), 'waiting': _dep('_frit_test_other:c')})
    _install_module(monkeypatch, {'c': _dep()}, '_frit_test_other')
    config = _deps(events, 'a', 'b', 'bad', 'waiting', bad={'fail_load': True})
    last = manager.generation

    def changed() -> bool:
        nonlocal last
        previous, last = last, manager.generation
        assert last >= previous
        return last != previous

    def read() -> None:
        manager.plugins()
        manager.modules()
        manager.loaded_plugin(_MODNAME, 'a')
        assert not manager.closed
        assert manager.default_modules is not None

    manager.load_plugin_module(_MODNAME, config)
    assert changed()
    manager.disable_module('_frit_test_other')
    assert changed()
    manager.disable_module('_frit_test_other')
    assert not changed()

    # Loads a and b, fails to load bad, and blocks waiting.
    manager.load_plugins(PluginKind.ROM)
    assert changed()
    assert _state(manager, 'bad') is PluginState.FAILED
    assert _state(manager, 'waiting') is PluginState.BLOCKED
    read()
    manager.load_plugins(PluginKind.ROM)
    manager.load_plugin_module(_MODNAME)
    assert not changed()

    manager.add_default_module('_frit_test_other')
    assert changed()
    manager.add_default_module('_frit_test_other')
    assert not changed()
    manager.enable_module('_frit_test_other')
    assert changed()
    assert _state(manager, 'waiting') is not PluginState.BLOCKED
    manager.enable_module('_frit_test_other')
    assert not changed()

    manager.load_plugins(PluginKind.ROM)
    assert changed()
    manager.reload_plugin(_MODNAME, 'a')
    assert changed()
    with pytest.raises(PluginException):
        manager.reload_plugin(_MODNAME, 'a', {'unknown': True})
    assert changed()
    manager.unload_plugin(_MODNAME, 'b')
    assert changed()
    manager.unload_plugin_module('_frit_test_other', disable=True)
    assert changed()

    read()
    assert not changed()
    manager.shutdown()
    assert changed()
    manager.shutdown()
    assert not changed()


def test_generation_failed_default_module(manager: PluginManager) -> None:
    '''The generation MUST increase when a default module that cannot be loaded is disabled.'''
    manager.add_default_module('_frit_test_missing_module')
    generation = manager.generation
    manager.load_default_modules()
    assert manager.generation > generation


def test_manager_weak_reference() -> None:
    '''Plugin managers MUST support weak references, which do not keep them alive.'''
    manager = PluginManager()
    reference = ref(manager)
    assert reference() is manager
    del manager
    gc.collect()
    assert reference() is None


def test_config_replaced(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A plugin MUST be reported to have replaced its configuration only until it gets a new instance.'''
    events: list[tuple[str, str]] = []
    _install_module(monkeypatch, {'a': _dep(), 'b': _dep('a'), 'good': _GoodPlugin})
    manager.load_plugin_module(_MODNAME, _deps(events, 'a', 'b'))
    manager.load_plugins(PluginKind.ROM)
    assert not any(info.config_replaced for info in manager.plugins())

    for pid in ('a', 'b'):
        plugin = _plugin(manager, pid, _DepBase)
        plugin.config = replace(plugin.config)
    assert {info.plugin_id for info in manager.plugins() if info.config_replaced} == {'a', 'b'}

    # The plugin and its dependent both get new instances.
    manager.reload_plugin(_MODNAME, 'a')
    assert not any(info.config_replaced for info in manager.plugins())

    plugin = _plugin(manager, 'a', _DepBase)
    plugin.config = replace(plugin.config)
    manager.unload_plugin(_MODNAME, 'a')
    assert not any(info.config_replaced for info in manager.plugins())
