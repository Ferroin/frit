# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Plugin API and support code for FRIT.'''

import logging

from abc import ABC, abstractmethod
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, Final, Protocol, Self, runtime_checkable

lazy from importlib import import_module

from .types.exceptions import FRITException

_LOGGER: Final = logging.getLogger(__name__)


class PluginException(FRITException):
    '''Raised when there is an issue defining, loading, or unloading a plugin.'''


class PluginUnavailable(PluginException):
    '''Used to signal that a plugin cannot operate, and thus is not available.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class _PluginMeta:
    '''Metadata for a FRIT plugin.

       This is used as the META property on a FritPlugin subclass based on the __init_subclass__ parameters. See the docstring for FritPlugin
       for info on what the properties mean.'''
    name: str


class FritPlugin(ABC):
    '''Base class for FRIT plugins.

       Plugins should subclass this and implement the required `plugin_load` hook.

       Plugins must define a name, which should be specified as an extra parameter on class declaration like so:

       `class MyPlugin(FritPlugin, name='My Custom Plugin'):`

       The lifecycle of an individual plugin is as follows:

       - The plugin class gets instantiated by passing all the additional keyword arguments passed to `frit.core.plugin.load_plugin()`. If
       the user is using a frontend that utilizes `frit.config`, these are populated from the configuration data located under the plugin
       entry for the plugin in the `plugins` section of the configuration file. At this stage, the plugin should check its configuration,
       as well as determining whether any required dependencies on the system are present. If the plugin wants to conditionally disable itself,
       then it should raise a PluginUnavailable exception from __init__(). The plugin should not do anything expensive here if it can avoid
       it, and MUST NOT register any new formats at this stage.
       - When FRIT determines it needs a given plugin, it will invoke the `plugin_load()` hook for that plugin with no arguments. This
       determination is based on what functionality the plugin reports it provides via the `plugin_provides_*` properties.
       - If FRIT determines at runtime that the plugin's functionality should be disabled, it will call the `plugin_unload()` hook. This
       SHOULD unregister any formats that were registered by `plugin_load()`, and generally perform any cleanup.
       - During teardown of the class when the interpreter exits, `plugin_unload()` will be automatically called.

       FRIT will track when a plugin has been explicitly loaded or unloaded and call the `plugin_load()`/`plugin_unload()` methods only if
       the plugin is unloaded/loaded respectively.

       A default `__init__()` is provided that saves the keyword arguments it gets passed as a dict in `self._config`.
       '''
    __slots__ = (
        '_config',
    )

    META: ClassVar[_PluginMeta]

    def __init_subclass__(
        cls: type[FritPlugin],
        /, *,
        name: str,
    ) -> None:
        if not name:
            raise PluginException('FRIT plugins must define a name.')

        cls.META = _PluginMeta(
            name=name,
        )

    def __init__(self: Self, **kwargs: Any) -> None:
        self._config = dict(kwargs)

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        '''Indicates whether or not the plugin will register any ROM formats when `plugin_load()` is called.'''
        return False

    @property
    def plugin_provides_patch_formats(self: Self) -> bool:
        '''Indicates whether or not the plugin will register any patch formats when `plugin_load()` is called.'''
        return False

    @property
    def plugin_provides_container_formats(self: Self) -> bool:
        '''Indicates whether or not the plugin will register any container formats when `plugin_load()` is called.'''
        return False

    @property
    def plugin_provides_dat_formats(self: Self) -> bool:
        '''Indicates whether or not the plugin will register any dat formats when `plugin_load()` is called.'''
        return False

    @abstractmethod
    def plugin_load(self: Self) -> bool:
        '''Perform any required setup of the plugin.

           This gets called during initialization once it is determined
           the plugin should be enabled.

           This method is guaranteed to be called only if it has never been called on a given instance or the `plugin_unload()` hook has been
           called since the last time `plugin_load()` was called.'''

    def plugin_unload(self: Self) -> None:
        '''Perform any required teardown of the plugin.

           This is called by the default `__del__()` implementation for
           FritPlugin, but may also be called in other cases.

           After this is called, the functionality provided by the
           plugin MUST become unavailable until the `plugin_load()`
           hook is called again.

           If the plugin registered any formats, then calling this should
           unregister those formats.

           This method is guaranteed to be called only if `plugin_load()` has been called on the plugin and `plugin_unload()` has not already
           been called since the last time `plugin_load()` was called.

           The default implementation is a no-op.'''


@runtime_checkable
class FritPluginModule(Protocol):
    '''Protocol for modules providing FRIT plugins.

       Plugin modules are expected to provide three top level variables:

       - `FRIT_PLUGINS`: Contains a mapping of plugin IDs to plugin
       classes. Plugin IDs MUST be composed only of ASCII letters,
       ASCII digits, `-`, and `_`. Plugin classes must be subclasses of
       FritPlugin that can be instantiated at runtime.
       - `FRIT_PLUGIN_VERSION`: The version of the plugin module, as a
       user-friendly string. This is what gets reported to the user when
       they query the loaded plugins.
       - `FRIT_PLUGIN_MODULE_NAME`: The name of the plugin module, as a
       user-friendly string. This is what gets reported to the user when
       they query the loaded plugins.
       '''
    FRIT_PLUGINS: Mapping[str, type[FritPlugin]]
    FRIT_PLUGIN_VERSION: str
    FRIT_PLUGIN_MODULE_NAME: str


_PLUGIN_MODULES: Final[dict[str, FritPluginModule]] = dict()
_LOADED_PLUGINS: Final[dict[tuple[str, str], FritPlugin]] = dict()
_UNLOADED_PLUGINS: Final[dict[tuple[str, str], FritPlugin]] = dict()


def load_plugin_module(
    modname: str,
    config: Mapping[str, Mapping[str, Any]] = frozendict(),
    exclude: Collection[str] = (),
) -> None:
    '''Load a plugin module for FRIT.

       The module name MUST be an absolute module name.'''
    _LOGGER.info(f'Loading plugin module: {modname}')

    if modname in _PLUGIN_MODULES:
        return

    ref = import_module(modname)

    if not isinstance(ref, FritPluginModule):
        _LOGGER.error(f'"{modname}" is not a FRIT plugin module.')
        raise PluginException(f'Requested plugin module "{modname}" is not a FRIT plugin module.')

    _LOGGER.info(f'Plugin module: {ref.FRIT_PLUGIN_MODULE_NAME} ({ref.FRIT_PLUGIN_VERSION})')

    _PLUGIN_MODULES[modname] = ref

    for pid, plugin in ref.FRIT_PLUGINS.items():
        if pid in exclude:
            _LOGGER.info(f'Skipping {plugin.META.name} ({pid}) from {ref.FRIT_PLUGIN_MODULE_NAME} ({ref.FRIT_PLUGIN_VERSION})')
            continue

        _LOGGER.info(f'Initializing {plugin.META.name} ({pid}) from {ref.FRIT_PLUGIN_MODULE_NAME} ({ref.FRIT_PLUGIN_VERSION})')

        try:
            pref = plugin(**config.get(pid, frozendict()))
        except PluginUnavailable as e:
            _LOGGER.info(f'Plugin requested being disabled with reason: {str(e)}')
            continue
        except Exception:
            _LOGGER.exception('Exception encountered while loading plugin')
            continue

        _UNLOADED_PLUGINS[(modname, pid)] = pref

    _LOGGER.info(f'Finished loading plugin module: {ref.FRIT_PLUGIN_MODULE_NAME} ({ref.FRIT_PLUGIN_VERSION})')


def load_rom_plugins() -> None:
    '''Load all ROM format plugins that are not currently loaded.'''
    _LOGGER.info('Loading ROM format plugins.')

    for ident, plugin in tuple(_UNLOADED_PLUGINS.items()):
        if not plugin.plugin_provides_rom_formats:
            continue

        modname, pluginname = ident

        _LOGGER.info(f'Loading formats from {modname}, plugin {pluginname}')

        plugin.plugin_load()
        _LOADED_PLUGINS[ident] = plugin
        del _UNLOADED_PLUGINS[ident]


def load_patch_plugins() -> None:
    '''Load all patch format plugins that are not currently loaded.'''
    _LOGGER.info('Loading patch format plugins.')

    for ident, plugin in tuple(_UNLOADED_PLUGINS.items()):
        if not plugin.plugin_provides_patch_formats:
            continue

        modname, pluginname = ident

        _LOGGER.info(f'Loading formats from {modname}, plugin {pluginname}')

        plugin.plugin_load()
        _LOADED_PLUGINS[ident] = plugin
        del _UNLOADED_PLUGINS[ident]


def load_container_plugins() -> None:
    '''Load all container format plugins that are not currently loaded.'''
    _LOGGER.info('Loading container format plugins.')

    for ident, plugin in tuple(_UNLOADED_PLUGINS.items()):
        if not plugin.plugin_provides_container_formats:
            continue

        modname, pluginname = ident

        _LOGGER.info(f'Loading formats from {modname}, plugin {pluginname}')

        plugin.plugin_load()
        _LOADED_PLUGINS[ident] = plugin
        del _UNLOADED_PLUGINS[ident]


def load_dat_plugins() -> None:
    '''Load all dat format plugins that are not currently loaded.'''
    _LOGGER.info('Loading dat format plugins.')

    for ident, plugin in tuple(_UNLOADED_PLUGINS.items()):
        if not plugin.plugin_provides_dat_formats:
            continue

        modname, pluginname = ident

        _LOGGER.info(f'Loading formats from {modname}, plugin {pluginname}')

        plugin.plugin_load()
        _LOADED_PLUGINS[ident] = plugin
        del _UNLOADED_PLUGINS[ident]
