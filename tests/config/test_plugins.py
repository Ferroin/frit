# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.config.plugins.'''

import logging

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Self, cast
lazy import sys
lazy import threading

lazy from pathlib import Path
lazy from types import ModuleType

import pytest

from frit.core.dat.plugin import DatabasePlugin, DatabasePluginConfig
from frit.core.plugin import FritPlugin, PluginRef
lazy import frit.config.plugins as plugins_module

lazy from frit.config import ConfigError
lazy from frit.config.model import BASE_DIR_KEY, Config
lazy from frit.config.plugins import load_plugin_modules, reload_plugin_modules
lazy from frit.core.plugin import PLUGIN_API_VERSION, PluginException, PluginKind, PluginManager, PluginState

if TYPE_CHECKING:
    from collections.abc import Mapping

    from frit.core.dat.plugin import FetchOptions, FetchProgress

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


class _Database(
    DatabasePlugin, name='Database', db_id='test-config-db', description='Test', dat_format='logiqx', homepage='https://example.invalid/',
):
    '''Database plugin that is never fetched.'''
    __slots__ = ()

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        raise AssertionError('not fetched')


def _install(monkeypatch: pytest.MonkeyPatch, modname: str, plugins: Mapping[str, type[FritPlugin[Any]]]) -> None:
    '''Install a synthetic plugin module under the given name.'''
    module = ModuleType(modname)
    vars(module).update(
        FRIT_PLUGIN_API_MIN_VERSION=PLUGIN_API_VERSION,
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
    config = Config.model_validate({'version': 1, 'plugins': {
        _FIRST: {'configured': {'value': 3}, 'plain': True},
        _SECOND: {'configured': None, 'plain': {}},
    }})

    load_plugin_modules(config, manager)

    assert _loaded(manager) == {
        (_FIRST, 'configured'): _Options(value=3),
        (_FIRST, 'plain'): None,
        (_SECOND, 'plain'): None,
    }


def test_database_state_dir(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, tmp_path: Path) -> None:
    '''Database plugins MUST get the configured state directory and chunk limit unless their settings give them.

    Excluded plugins MUST NOT get them.
    '''
    _install(monkeypatch, _FIRST, {'db': _Database, 'other': _Database, 'excluded': _Database, 'plain': _PlainPlugin})
    config = Config.model_validate({'version': 1, 'state-dir': str(tmp_path), 'cache': {'dat': {'mem-entries': 5}}, 'plugins': {
        _FIRST: {
            'other': {'state_dir': str(tmp_path / 'other'), 'source_url': 'https://example.invalid/', 'mem_entries': 2},
            'excluded': False,
        },
        _SECOND: False,
    }})

    load_plugin_modules(config, manager)

    assert _loaded(manager) == {
        (_FIRST, 'db'): DatabasePluginConfig(state_dir=tmp_path, mem_entries=5),
        (_FIRST, 'other'): DatabasePluginConfig(state_dir=tmp_path / 'other', source_url='https://example.invalid/', mem_entries=2),
        (_FIRST, 'plain'): None,
    }


def test_relative_plugin_paths(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, tmp_path: Path) -> None:
    '''Relative paths in plugin options marked with PATH_OPTION MUST resolve against the directory of the configuration file.

    Absolute paths, paths starting with `~`, and options that are not marked MUST be passed on unchanged.
    '''
    _install(monkeypatch, _FIRST, {'db': _Database, 'other': _Database})
    config = Config.model_validate({'version': 1, 'state-dir': str(tmp_path), 'plugins': {_FIRST: {
        'db': {'state_dir': 'state', 'discover_paths': ['dats', str(tmp_path / 'abs')], 'source_url': 'relative/url'},
        'other': {'discover_paths': ['~/dats']},
    }}}, context={BASE_DIR_KEY: tmp_path / 'conf'})

    load_plugin_modules(config, manager)

    loaded = _loaded(manager)
    assert loaded[(_FIRST, 'db')] == DatabasePluginConfig(
        state_dir=tmp_path / 'conf' / 'state', discover_paths=(tmp_path / 'conf' / 'dats', tmp_path / 'abs'),
        source_url='relative/url', mem_entries=config.cache.dat.mem_entries,
    )
    other = loaded[(_FIRST, 'other')]
    assert isinstance(other, DatabasePluginConfig)
    assert other.discover_paths == (Path('~/dats'),)


def test_factory_module_options(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, tmp_path: Path) -> None:
    '''Modules providing FRIT_PLUGINS through a factory MUST get path resolution and database defaults like mappings do.'''
    calls: list[tuple[int, int]] = []

    def factory(major: int, minor: int, /) -> dict[str, type[FritPlugin[Any]]]:
        calls.append((major, minor))
        return {'db': _Database, 'other': _Database}

    _install(monkeypatch, _FIRST, cast('Mapping[str, type[FritPlugin[Any]]]', factory))
    config = Config.model_validate({'version': 1, 'state-dir': str(tmp_path), 'cache': {'dat': {'mem-entries': 5}}, 'plugins': {
        _FIRST: {'other': {'state_dir': 'state'}},
        _SECOND: False,
    }}, context={BASE_DIR_KEY: tmp_path / 'conf'})

    load_plugin_modules(config, manager)

    assert calls
    assert set(calls) == {PLUGIN_API_VERSION}
    assert _loaded(manager) == {
        (_FIRST, 'db'): DatabasePluginConfig(state_dir=tmp_path, mem_entries=5),
        (_FIRST, 'other'): DatabasePluginConfig(state_dir=tmp_path / 'conf' / 'state', mem_entries=5),
    }


def test_relative_plugin_paths_without_file(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, tmp_path: Path) -> None:
    '''Plugin options MUST be passed on unchanged when the configuration was not loaded from a file.'''
    _install(monkeypatch, _FIRST, {'db': _Database})
    config = Config.model_validate({'version': 1, 'state-dir': str(tmp_path), 'plugins': {_FIRST: {'db': {'state_dir': 'state'}}}})

    load_plugin_modules(config, manager)

    assert _loaded(manager)[(_FIRST, 'db')] == DatabasePluginConfig(state_dir=Path('state'), mem_entries=config.cache.dat.mem_entries)


def test_database_state_dir_import_failure(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''A module that cannot be imported MUST be reported by loading it, not by looking for its database plugins.'''
    monkeypatch.setitem(sys.modules, _FIRST, None)
    config = Config.model_validate({'version': 1, 'plugins': {_FIRST: True}})

    with pytest.raises(ConfigError, match=_FIRST):
        load_plugin_modules(config, manager)


@pytest.mark.parametrize('settings', (True, {}), ids=('true', 'empty'))
def test_module_enabled(manager: PluginManager, settings: object) -> None:
    '''A module set to true or an empty mapping MUST have all of its plugins enabled without configuration.'''
    load_plugin_modules(Config.model_validate({'version': 1, 'plugins': {_FIRST: settings}}), manager)

    assert _loaded(manager) == {(_FIRST, 'configured'): _Options(), (_FIRST, 'plain'): None}


@pytest.mark.parametrize('settings', (False, None), ids=('false', 'null'))
def test_module_disabled(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, settings: object) -> None:
    '''A module set to false or null MUST NOT be loaded, even when it is advertised by an installed distribution.'''
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: (_FIRST,))

    load_plugin_modules(Config.model_validate({'version': 1, 'plugins': {_FIRST: settings}}), manager)

    assert manager.modules() == ()


def test_module_order(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Configured modules MUST be loaded in order, followed by advertised modules that are not configured.'''
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: (_DISCOVERED, _FIRST))

    load_plugin_modules(Config.model_validate({'version': 1, 'plugins': {_SECOND: True, _FIRST: {'plain': False}}}), manager)

    assert [i.module for i in manager.modules()] == [_SECOND, _FIRST, _DISCOVERED]
    assert (_FIRST, 'plain') not in _loaded(manager)


@pytest.mark.parametrize('modname', ('_frit_test_missing_module', 'sys'), ids=('missing', 'not-plugin-module'))
def test_configured_module_failure(manager: PluginManager, modname: str) -> None:
    '''A configured module that cannot be loaded MUST raise ConfigError naming it.'''
    with pytest.raises(ConfigError, match=f'Failed to load plugin module {modname}: '):
        load_plugin_modules(Config.model_validate({'version': 1, 'plugins': {modname: True}}), manager)


def test_discovered_module_failure(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''An advertised module that is not configured and cannot be loaded MUST be warned about without stopping other modules.'''
    caplog.set_level(logging.WARNING)
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: ('_frit_test_missing_module', _FIRST))

    load_plugin_modules(Config.model_validate({'version': 1}), manager)

    assert [i.module for i in manager.modules()] == [_FIRST]
    assert [r.getMessage().split(':')[0] for r in caplog.records if r.levelname == 'WARNING'] == [
        'Failed to load advertised plugin module _frit_test_missing_module',
    ]


def test_default_manager(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Modules MUST be loaded into PLUGIN_MANAGER when no manager is given.'''
    monkeypatch.setattr(plugins_module, 'PLUGIN_MANAGER', manager)

    load_plugin_modules(Config.model_validate({'version': 1, 'plugins': {_FIRST: True}}))

    assert [i.module for i in manager.modules()] == [_FIRST]


def test_default_modules_first(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Default modules MUST be loaded first, with their configuration if they are listed, before other modules.'''
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: (_DISCOVERED,))
    manager.add_default_module(_SECOND)

    load_plugin_modules(Config.model_validate({'version': 1, 'plugins': {_FIRST: True, _SECOND: {'configured': {'value': 2}}}}), manager)

    assert [i.module for i in manager.modules()] == [_SECOND, _FIRST, _DISCOVERED]
    assert _loaded(manager)[(_SECOND, 'configured')] == _Options(value=2)


def test_default_module_disabled(manager: PluginManager) -> None:
    '''A default module set to false MUST be disabled, so that it is not loaded when plugins are loaded later.'''
    manager.add_default_module(_FIRST)

    load_plugin_modules(Config.model_validate({'version': 1, 'plugins': {_FIRST: False}}), manager)
    manager.load_plugins(PluginKind.ROM)

    assert manager.modules() == ()


def test_disable_loaded_module(manager: PluginManager) -> None:
    '''Disabling a module that is already loaded MUST raise ConfigError.'''
    manager.load_plugin_module(_FIRST)

    with pytest.raises(ConfigError, match=f'Failed to disable plugin module {_FIRST}: '):
        load_plugin_modules(Config.model_validate({'version': 1, 'plugins': {_FIRST: False}}), manager)


def test_default_module_failure(manager: PluginManager) -> None:
    '''A default module that cannot be loaded MUST raise ConfigError.'''
    manager.add_default_module('_frit_test_missing_module')

    with pytest.raises(ConfigError, match='Failed to load plugin module _frit_test_missing_module: '):
        load_plugin_modules(Config.model_validate({'version': 1}), manager)


class _DependentPlugin(FritPlugin, name='Dependent', requires=(PluginRef(module=_FIRST, plugin_id='plain'),)):
    '''Plugin requiring the plain plugin of the first module.'''
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pass


def _config(plugins: Mapping[str, object]) -> Config:
    '''Build a configuration with the given plugins section.'''
    return Config.model_validate({'version': 1, 'plugins': plugins})


def _reload(manager: PluginManager, old: Mapping[str, object], new: Mapping[str, object]) -> None:
    '''Load the plugin modules for `old`, and then apply the changes to `new`.'''
    load_plugin_modules(_config(old), manager)
    reload_plugin_modules(_config(old), _config(new), manager)


def _states(manager: PluginManager) -> dict[tuple[str, str], PluginState]:
    '''Return the state of each plugin, keyed by module and plugin ID.'''
    return {(i.module, i.plugin_id): i.state for i in manager.plugins()}


def test_reload_plugin_config(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Plugins whose configuration changed, or that were enabled, MUST be reloaded and loaded with a single reload_plugins() call.'''
    calls: list[dict[tuple[str, str], object]] = []
    reload_plugins = PluginManager.reload_plugins

    def record(self: PluginManager, changes: Mapping[tuple[str, str], Any]) -> None:
        calls.append(dict(changes))
        reload_plugins(self, changes)

    monkeypatch.setattr(PluginManager, 'reload_plugins', record)
    load_plugin_modules(_config({_FIRST: {'configured': {'value': 1}}, _SECOND: {'plain': False}}), manager)
    plain = manager._plugins[(_FIRST, 'plain')]

    reload_plugin_modules(
        _config({_FIRST: {'configured': {'value': 1}}, _SECOND: {'plain': False}}),
        _config({_FIRST: {'configured': {'value': 2}}, _SECOND: {'plain': True}}),
        manager,
    )

    assert calls == [{(_FIRST, 'configured'): {'value': 2}, (_SECOND, 'plain'): None}]
    assert _loaded(manager)[(_FIRST, 'configured')] == _Options(value=2)
    assert manager._plugins[(_FIRST, 'plain')] is plain
    assert _states(manager) == {
        (_FIRST, 'configured'): PluginState.LOADED,
        (_FIRST, 'plain'): PluginState.UNLOADED,
        (_SECOND, 'configured'): PluginState.UNLOADED,
        (_SECOND, 'plain'): PluginState.LOADED,
    }


def test_reload_nothing_changed(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Reloading with an unchanged configuration MUST NOT change any plugins.'''
    monkeypatch.setattr(PluginManager, 'reload_plugins', lambda self, changes: pytest.fail('must not be called'))
    settings = {_FIRST: {'configured': {'value': 1}, 'plain': False}, _SECOND: False}

    _reload(manager, settings, settings)

    assert _states(manager) == {(_FIRST, 'configured'): PluginState.UNLOADED}


def test_reload_disable_module(manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''A module disabled by the new configuration MUST be unloaded and disabled, and plugins requiring it MUST be warned about.'''
    with pytest.MonkeyPatch.context() as mp:
        _install(mp, _SECOND, {'dependent': _DependentPlugin, 'plain': _PlainPlugin})
        _reload(manager, {_FIRST: True, _SECOND: True}, {_FIRST: False, _SECOND: True})

    assert [i.module for i in manager.modules()] == [_SECOND]
    assert _states(manager)[(_SECOND, 'dependent')] is PluginState.BLOCKED
    assert f'Disabling {_FIRST}, which is required by plugins that will be blocked: {_SECOND}:dependent' in caplog.text

    with pytest.raises(PluginException, match='is disabled'):
        manager.load_plugin_module(_FIRST)


def test_reload_disable_unloaded_module(manager: PluginManager) -> None:
    '''A module disabled by the new configuration that is not loaded MUST still be disabled.'''
    reload_plugin_modules(_config({_FIRST: True}), _config({_FIRST: False}), manager)

    with pytest.raises(PluginException, match='is disabled'):
        manager.load_plugin_module(_FIRST)


def test_reload_enable_module(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Modules that are disabled by the old configuration, newly listed, or newly advertised MUST be loaded with their configuration.'''
    _reload(manager, {_FIRST: False}, {_FIRST: {'configured': {'value': 4}}, _SECOND: True})

    assert [i.module for i in manager.modules()] == [_FIRST, _SECOND]
    assert _loaded(manager)[(_FIRST, 'configured')] == _Options(value=4)

    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: (_DISCOVERED,))
    reload_plugin_modules(_config({_FIRST: True, _SECOND: True}), _config({_FIRST: True, _SECOND: True}), manager)

    assert [i.module for i in manager.modules()] == [_FIRST, _SECOND, _DISCOVERED]


def test_reload_unblocks(manager: PluginManager) -> None:
    '''Enabling a module again MUST unblock the plugins requiring it.'''
    with pytest.MonkeyPatch.context() as mp:
        _install(mp, _SECOND, {'dependent': _DependentPlugin})
        _reload(manager, {_FIRST: True, _SECOND: True}, {_FIRST: False, _SECOND: True})
        reload_plugin_modules(_config({_FIRST: False, _SECOND: True}), _config({_FIRST: True, _SECOND: True}), manager)

    assert _states(manager)[(_SECOND, 'dependent')] is PluginState.UNLOADED


def test_reload_disable_plugin(manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''Plugins disabled by the new configuration MUST be unloaded, and plugins requiring them MUST be warned about.'''
    with pytest.MonkeyPatch.context() as mp:
        _install(mp, _SECOND, {'dependent': _DependentPlugin})
        _reload(manager, {_FIRST: True, _SECOND: True}, {_FIRST: {'plain': False, 'configured': None}, _SECOND: True})

    assert _states(manager) == {
        (_FIRST, 'configured'): PluginState.REMOVED,
        (_FIRST, 'plain'): PluginState.REMOVED,
        (_SECOND, 'dependent'): PluginState.BLOCKED,
    }
    assert f'Disabling {_FIRST}:plain, which is required by plugins that will be blocked: {_SECOND}:dependent' in caplog.text
    assert f'Disabling {_FIRST}:configured' not in caplog.text


def test_reload_unknown_plugin(manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''Disabling a plugin that the module does not provide MUST only be warned about.'''
    _reload(manager, {_FIRST: True}, {_FIRST: {'missing': False}})

    assert f'Failed to unload plugin missing from {_FIRST}: ' in caplog.text


def test_reload_module_failure(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''A listed module that cannot be loaded MUST raise ConfigError, and an advertised one MUST only be warned about.'''
    with pytest.raises(ConfigError, match='Failed to load plugin module _frit_test_missing_module: '):
        reload_plugin_modules(_config({}), _config({'_frit_test_missing_module': True}), manager)

    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: ('_frit_test_missing_module',))
    reload_plugin_modules(_config({}), _config({}), manager)

    assert 'Failed to load advertised plugin module _frit_test_missing_module: ' in caplog.text


def test_reload_plugin_failure(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, caplog: pytest.LogCaptureFixture) -> None:
    '''A listed plugin that cannot be reloaded MUST raise ConfigError, and one of an advertised module MUST only be warned about.'''
    with pytest.raises(ConfigError, match='Failed to reload plugins: '):
        _reload(manager, {_FIRST: True}, {_FIRST: {'configured': {'unknown': 1}}})

    def fail(self: PluginManager, changes: Mapping[tuple[str, str], Any]) -> None:
        raise PluginException('Failed to reload plugins: broken')

    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: (_DISCOVERED,))
    monkeypatch.setattr(PluginManager, 'reload_plugins', fail)
    load_plugin_modules(_config({_DISCOVERED: {'configured': {'value': 1}}}), manager)
    reload_plugin_modules(_config({_DISCOVERED: {'configured': {'value': 1}}}), _config({}), manager)

    assert 'Failed to reload plugins: broken' in caplog.text

    with pytest.raises(ConfigError, match='Failed to reload plugins: broken'):
        reload_plugin_modules(_config({_DISCOVERED: {'configured': {'value': 1}}}), _config({_DISCOVERED: True}), manager)


def test_resolve_path_non_path_and_missing_module(tmp_path: Path) -> None:
    '''_resolve_path MUST leave non-path values unchanged, and _resolve_path_options MUST ignore unimportable modules.'''
    assert plugins_module._resolve_path(123, tmp_path) == 123
    plugin_config: dict[str, Mapping[str, Any]] = {'p': {'path': 'rel'}}
    plugins_module._resolve_path_options('_frit_test_unimportable_module', plugin_config, tmp_path)
    assert plugin_config == {'p': {'path': 'rel'}}


def test_reload_default_manager(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Changes MUST be applied to PLUGIN_MANAGER when no manager is given.'''
    monkeypatch.setattr(plugins_module, 'PLUGIN_MANAGER', manager)

    reload_plugin_modules(_config({}), _config({_FIRST: True}))

    assert [i.module for i in manager.modules()] == [_FIRST]


def test_concurrent_reload_is_serialized(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    '''Concurrent calls to reload_plugin_modules on the same manager MUST NOT interleave.'''
    entered = threading.Event()
    release = threading.Event()
    active = 0
    overlapped = False
    orig_refresh = PluginManager.refresh_advertised_modules

    def traced_refresh(self: PluginManager) -> None:
        nonlocal active, overlapped
        active += 1

        if active > 1:
            overlapped = True

        orig_refresh(self)

        if not entered.is_set():
            entered.set()
            release.wait(timeout=5)

        active -= 1

    monkeypatch.setattr(PluginManager, 'refresh_advertised_modules', traced_refresh)

    errors: list[BaseException] = []

    def worker(modname: str) -> None:
        try:
            reload_plugin_modules(_config({}), _config({modname: True}), manager)
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    t1 = threading.Thread(target=worker, args=(_FIRST,))
    t2 = threading.Thread(target=worker, args=(_SECOND,))
    t1.start()
    assert entered.wait(timeout=5)
    t2.start()
    release.set()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert not errors
    assert not overlapped
    assert {i.module for i in manager.modules()} == {_FIRST, _SECOND}


@pytest.mark.parametrize('required_fails', (False, True))
def test_mixed_reload_failure_attribution(
    required_fails: bool, monkeypatch: pytest.MonkeyPatch, manager: PluginManager, caplog: pytest.LogCaptureFixture,
) -> None:
    from frit.core.plugin import PluginReloadError

    _install(monkeypatch, _FIRST, {'database': _Database})
    manager.add_default_module(_FIRST)
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: (_DISCOVERED,))
    old = _config({_DISCOVERED: {'configured': {'value': 1}}})
    new = Config.model_validate({'version': 1, 'cache': {'dat': {'mem-entries': 11}}})
    load_plugin_modules(old, manager)

    def fail(self: PluginManager, changes: Mapping[tuple[str, str], Any]) -> None:
        assert set(changes) == {(_FIRST, 'database'), (_DISCOVERED, 'configured')}
        ref = PluginRef(module=_FIRST, plugin_id='database') if required_fails else PluginRef(module=_DISCOVERED, plugin_id='configured')
        raise PluginReloadError({ref: 'failed'})

    monkeypatch.setattr(PluginManager, 'reload_plugins', fail)
    if required_fails:
        with pytest.raises(ConfigError, match=f'{_FIRST}:database'):
            reload_plugin_modules(old, new, manager)
    else:
        reload_plugin_modules(old, new, manager)
        assert f'{_DISCOVERED}:configured' in caplog.text
