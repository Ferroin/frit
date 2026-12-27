# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Loading of the plugin modules selected by the `plugins` section of the configuration.'''

import logging
import os

from typing import TYPE_CHECKING
lazy from importlib import import_module
lazy from os import PathLike
lazy from pathlib import Path

from frit.core.types.cache import KeyedLock
lazy from frit.core.dat.plugin import DatabasePlugin
lazy from frit.core.plugin import (
    PLUGIN_MANAGER,
    PluginException,
    PluginManager,
    PluginReloadError,
    PluginState,
    discover_plugin_modules,
    path_options,
    validate_plugin_module,
)
lazy from frit.core.types.warnings import PluginWarning
lazy from frit.core.util import warn_with_cause

lazy from .loader import ConfigError

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any, Final, Literal

    from frit.core.plugin import PluginRef

    from .model import Config, PluginSettings

_LOGGER: Final = logging.getLogger(__name__)
# The directory of frit.config, which is skipped so that warnings refer to external code.
_CONFIG_PREFIX: Final = os.path.join(os.path.dirname(os.path.abspath(__file__)), '')
_MANAGER_LOCKS: Final[KeyedLock[int]] = KeyedLock()

type _ModuleArgs = tuple[Mapping[str, Mapping[str, Any]], tuple[str, ...]]


def configured_plugin_settings(config: Config, module: str, plugin_id: str, /) -> PluginSettings:
    '''Return the configured selector or options for a plugin, including its module's default.'''
    settings = config.plugins.get(module, True)
    return settings.get(plugin_id, True) if isinstance(settings, frozendict) else settings


def plugin_status(settings: PluginSettings, /) -> Literal['enabled', 'disabled']:
    '''Report whether a plugin is enabled in the configuration.'''
    return 'disabled' if settings is False or settings is None else 'enabled'


def requirement_status(specified: bool, /) -> Literal['specified', 'unspecified']:
    '''Report whether a configuration option was explicitly supplied.'''
    return 'specified' if specified else 'unspecified'


def _database_plugins(modname: str) -> tuple[str, ...]:
    '''Return the IDs of the database plugins provided by a plugin module, or none if it cannot be imported.

    Errors are left for loading the module to report.
    '''
    try:
        plugins = validate_plugin_module(modname, import_module(modname)).FRIT_PLUGINS
        return tuple(pid for pid, plugin in plugins.items() if isinstance(plugin, type) and issubclass(plugin, DatabasePlugin))
    except Exception:
        return ()


def _resolve_path(value: Any, base_dir: Path, /) -> Any:
    '''Resolve a relative path, or each relative path in a list or tuple, against `base_dir`, keeping its type.

    Paths that are absolute once `~` is expanded are returned unchanged, leaving `~` for the plugin to expand, and so are
    values of other types, for the plugin to reject.
    '''
    if isinstance(value, (list, tuple)):
        return type(value)(_resolve_path(each, base_dir) for each in value)

    if not isinstance(value, (str, PathLike)):
        return value

    path = Path(value).expanduser()

    if path.is_absolute():
        return value

    return str(base_dir / path) if isinstance(value, str) else base_dir / path


def _resolve_path_options(modname: str, plugin_config: dict[str, Mapping[str, Any]], base_dir: Path, /) -> None:
    '''Resolve the options marked with `PATH_OPTION` in the plugin configuration of a module against `base_dir`, in place.

    Nothing is resolved if the module cannot be imported; loading it reports the error.
    '''
    try:
        plugins = validate_plugin_module(modname, import_module(modname)).FRIT_PLUGINS
    except Exception:
        return

    for pid, values in plugin_config.items():
        meta = getattr(plugins.get(pid), 'META', None)
        schema = getattr(meta, 'config', None)

        if schema is not None and (names := path_options(schema) & values.keys()):
            plugin_config[pid] = {**values, **{name: _resolve_path(values[name], base_dir) for name in names}}


def _module_args(config: Config, modname: str) -> _ModuleArgs | None:
    '''Return the plugin configuration and excluded plugin IDs for a module, or None if the module is disabled.

    Database plugins of the module that are not excluded get the `state-dir` option of the configuration as their `state_dir`,
    and its `cache.dat.mem-entries` option as their `mem_entries`, unless their settings give them. Relative paths given for
    plugin options marked with `PATH_OPTION` are resolved against the directory of the configuration file.
    '''
    settings = config.plugins.get(modname, True)

    if settings is False or settings is None:
        return None

    plugins = {} if settings is True else settings
    plugin_config: dict[str, Mapping[str, Any]] = {
        pid: value for pid, value in plugins.items() if not isinstance(value, bool) and value is not None
    }
    exclude = tuple(pid for pid, value in plugins.items() if value is False or value is None)

    if plugin_config and config.base_dir is not None:
        _resolve_path_options(modname, plugin_config, config.base_dir)

    for pid in _database_plugins(modname):
        if pid not in exclude:
            plugin_config[pid] = {'state_dir': config.state_dir, 'mem_entries': config.cache.dat.mem_entries, **plugin_config.get(pid, {})}

    return (plugin_config, exclude)


def load_plugin_modules(config: Config, manager: PluginManager | None = None) -> None:
    '''Load the plugin modules selected by `config` into `manager`, which defaults to `PLUGIN_MANAGER`.

    The default modules of the manager, which provide the built-in formats, are loaded first, in the order they were added,
    followed by the other modules listed in the `plugins` section, in the order they are listed, and then the modules advertised
    by installed distributions that are not listed, in the order returned by `discover_plugin_modules()`. Modules and plugins
    set to `false` are not loaded, and disabled modules are also disabled in the manager, so that they are not loaded as
    default modules later. Plugins set to a mapping receive it as their configuration, and all other plugins are loaded without
    configuration.

    Loading the modules initializes their plugins. The plugins are loaded later, when a format registry of a kind they provide
    is first read.

    Raises ConfigError if a default module or a module listed in the `plugins` section cannot be loaded, or if a module set to
    `false` was already loaded. Failures to load advertised modules that are not listed emit a `PluginWarning` instead.
    '''
    manager = PLUGIN_MANAGER if manager is None else manager

    with _MANAGER_LOCKS.hold(id(manager)):
        configured = config.plugins
        defaults = manager.default_modules
        modules = dict.fromkeys((*defaults, *configured, *discover_plugin_modules()))

        for modname in modules:
            args = _module_args(config, modname)

            if args is None:
                _LOGGER.info(f'Plugin module {modname} is disabled by the configuration.')

                try:
                    manager.disable_module(modname)
                except PluginException as e:
                    raise ConfigError(f'Failed to disable plugin module {modname}: {e}') from e

                continue

            try:
                manager.load_plugin_module(modname, *args)
            except Exception as e:
                if modname in configured or modname in defaults:
                    raise ConfigError(f'Failed to load plugin module {modname}: {e}') from e

                warn_with_cause(f'Failed to load advertised plugin module {modname}: {e}', PluginWarning, e, skip_file_prefixes=(_CONFIG_PREFIX,))


def _warn_dependents(manager: PluginManager, modname: str, plugin_id: str | None) -> None:
    '''Warn about the plugins that require a plugin, or a plugin of a module, that is being unloaded.

    Plugins of the module itself are not listed when a whole module is being unloaded.
    '''
    def targeted(ref: PluginRef) -> bool:
        return ref.module == modname and (plugin_id is None or ref.plugin_id == plugin_id)

    dependents = sorted(
        f'{info.module}:{info.plugin_id}' for info in manager.plugins()
        if info.state not in (PluginState.FAILED, PluginState.REMOVED) and not (plugin_id is None and info.module == modname)
        and any(map(targeted, info.requires))
    )

    if dependents:
        target = modname if plugin_id is None else f'{modname}:{plugin_id}'
        _LOGGER.warning(f'Disabling {target}, which is required by plugins that will be blocked: {", ".join(dependents)}')


def reload_plugin_modules(old: Config, new: Config, manager: PluginManager | None = None) -> None:
    '''Apply the changes between the `plugins` sections of `old` and `new` to the plugin modules loaded in `manager`.

    `old` MUST be the configuration the modules were last loaded or reloaded with, and `manager` defaults to `PLUGIN_MANAGER`.
    The modules advertised by installed distributions are discovered again first, and the modules considered are those that
    `load_plugin_modules()` would consider for either configuration. The changes are then applied in this order:

    - Modules that are disabled by `new` but were not by `old` are unloaded, if loaded, and disabled.
    - Modules that are enabled by `new` and are not loaded, such as modules that were disabled by `old` or are newly listed,
      are enabled and loaded with their configuration from `new`.
    - Plugins of modules that stay loaded that are enabled by `new`, and whose configuration differs from `old` or that were
      disabled by `old`, are reloaded with their configuration from `new` with a single `PluginManager.reload_plugins()` call.
    - Plugins of modules that stay loaded that are disabled by `new` but were not by `old` are unloaded.

    Plugins requiring a module or plugin that is unloaded are BLOCKED, and are listed in a warning. This is not an error.

    Raises ConfigError if a default module or a module listed in the `plugins` section of `new` cannot be loaded, or if a plugin
    of such a module cannot be reloaded. Failures of other modules and plugins emit a `PluginWarning` instead.
    '''
    manager = PLUGIN_MANAGER if manager is None else manager

    with _MANAGER_LOCKS.hold(id(manager)):
        manager.refresh_advertised_modules()
        defaults = manager.default_modules
        required = {*defaults, *new.plugins}
        modules = dict.fromkeys((*defaults, *old.plugins, *new.plugins, *discover_plugin_modules()))
        loaded = {info.module for info in manager.modules()}
        changes: dict[tuple[str, str], Mapping[str, Any] | None] = {}
        removed: list[tuple[str, str]] = []

        for modname in modules:
            if _module_args(new, modname) is None and (modname in loaded or _module_args(old, modname) is not None):
                _LOGGER.info(f'Plugin module {modname} is disabled by the configuration.')
                _warn_dependents(manager, modname, None)
                manager.unload_plugin_module(modname, disable=True)
                loaded.discard(modname)

        for modname in modules:
            args = _module_args(new, modname)

            if args is None:
                continue

            if modname not in loaded:
                manager.enable_module(modname)

                try:
                    manager.load_plugin_module(modname, *args)
                except Exception as e:
                    if modname in required:
                        raise ConfigError(f'Failed to load plugin module {modname}: {e}') from e

                    warn_with_cause(
                        f'Failed to load advertised plugin module {modname}: {e}', PluginWarning, e, skip_file_prefixes=(_CONFIG_PREFIX,),
                    )

                continue

            old_config, old_exclude = _module_args(old, modname) or ({}, ())
            new_config, new_exclude = args

            for pid in dict.fromkeys((*old_config, *old_exclude, *new_config, *new_exclude)):
                if pid in new_exclude:
                    if pid not in old_exclude:
                        removed.append((modname, pid))
                elif pid in old_exclude or old_config.get(pid) != new_config.get(pid):
                    changes[(modname, pid)] = new_config.get(pid)

        if changes:
            try:
                manager.reload_plugins(changes)
            except PluginReloadError as e:
                fatal = {ref: reason for ref, reason in e.failures.items() if ref.module in required}
                for ref, reason in e.failures.items():
                    if ref.module not in required:
                        warn_with_cause(f'Failed to reload advertised plugin {ref}: {reason}', PluginWarning, skip_file_prefixes=(_CONFIG_PREFIX,))
                if fatal:
                    raise ConfigError(str(PluginReloadError(fatal))) from e
            except PluginException as e:
                if any(modname in required for modname, _ in changes):
                    raise ConfigError(str(e)) from e

                warn_with_cause(str(e), PluginWarning, e, skip_file_prefixes=(_CONFIG_PREFIX,))

        for modname, pid in removed:
            _LOGGER.info(f'Plugin {pid} from {modname} is disabled by the configuration.')
            _warn_dependents(manager, modname, pid)

            try:
                manager.unload_plugin(modname, pid)
            except PluginException as e:
                warn_with_cause(f'Failed to unload plugin {pid} from {modname}: {e}', PluginWarning, e, skip_file_prefixes=(_CONFIG_PREFIX,))


__all__: Final = (
    'configured_plugin_settings',
    'load_plugin_modules',
    'plugin_status',
    'reload_plugin_modules',
    'requirement_status',
)
