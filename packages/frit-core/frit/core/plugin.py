# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Plugin API and support code for FRIT.'''

import atexit
import logging
import re

from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, is_dataclass
from enum import Enum
from typing import Any, ClassVar, Final, Protocol, Self, cast, runtime_checkable

lazy from importlib import import_module
lazy from importlib.metadata import entry_points
lazy from inspect import isabstract
lazy from threading import RLock

from .types.exceptions import FRITException

_LOGGER: Final = logging.getLogger(__name__)

PLUGIN_API_VERSION: Final = 1
'''Version of the plugin API provided by this module.

   This is incremented whenever an incompatible change is made to the plugin API. Plugin modules declare the version they were written
   for in `FRIT_PLUGIN_API_VERSION`, and are only loaded if it matches exactly.'''


class PluginException(FRITException):
    '''Raised when there is an issue defining, loading, or unloading a plugin.'''
    __slots__ = ()


class PluginUnavailable(PluginException):
    '''Used to signal that a plugin cannot operate, and thus is not available.'''
    __slots__ = ()


@dataclass(kw_only=True, frozen=True, slots=True)
class _PluginMeta:
    '''Metadata for a FRIT plugin.

       This is used as the META property on a FritPlugin subclass based on the __init_subclass__ parameters. See the docstring for FritPlugin
       for info on what the properties mean.'''
    name: str
    config: type[object] | None


class FritPlugin[ConfigT = None](ABC):
    '''Base class for FRIT plugins.

       Plugins should subclass this and implement the required `plugin_load` hook.

       Plugins must define a name, which should be specified as an extra parameter on class declaration like so:

       `class MyPlugin(FritPlugin, name='My Custom Plugin'):`

       The name MAY be omitted on intermediate base classes that are not meant to be loaded directly. Only classes that define their own
       name, and that implement all abstract methods, can be provided by a plugin module.

       Plugins that accept configuration MUST declare it as a dataclass, which SHOULD be frozen and keyword-only, passed as the `config`
       class parameter alongside the name, and SHOULD parameterize FritPlugin with the same type so the configuration is typed:

       `class MyPlugin(FritPlugin[MyConfig], name='My Custom Plugin', config=MyConfig):`

       Plugins without a `config` class parameter do not accept any configuration, and receive None as their configuration.

       The lifecycle of an individual plugin is as follows:

       - The configuration dataclass is constructed from the keyword arguments given for the plugin in the `config` argument of
       `frit.core.plugin.load_plugin_module()`, and the plugin class is instantiated with it as the only argument. If the user is using a
       frontend that utilizes `frit.config`, these are populated from the configuration data located under the plugin entry for the plugin
       in the `plugins` section of the configuration file. If constructing the configuration fails, such as because of unknown or missing
       options, the plugin is skipped. Values are not type-checked unless the dataclass does so itself, for example in `__post_init__()`.
       At this stage, the plugin should check its configuration,
       as well as determining whether any required dependencies on the system are present. If the plugin wants to conditionally disable itself,
       then it should raise a PluginUnavailable exception from __init__(). The plugin should not do anything expensive here if it can avoid
       it, and MUST NOT register any new formats at this stage.
       - When FRIT determines it needs a given plugin, it will invoke the `plugin_load()` hook for that plugin with no arguments. This
       determination is based on what functionality the plugin reports it provides via the `plugin_provides_*` properties, which are
       checked again each time FRIT looks for plugins to load. If `plugin_load()` raises an exception, the plugin is marked as failed and
       is never loaded again.
       - When the interpreter exits, `plugin_unload()` is called on every loaded plugin, in the reverse of the order they were loaded in.

       Each hook is called at most once per plugin instance, and `plugin_unload()` is only called if `plugin_load()` completed
       successfully. Plugins are never reloaded after being unloaded.

       A default `__init__()` is provided that saves the configuration it gets passed in `self.config`.
       '''
    __slots__ = (
        'config',
    )

    META: ClassVar[_PluginMeta]

    def __init_subclass__(
        cls: type[Self],
        /, *,
        name: str | None = None,
        config: type[object] | None = None,
    ) -> None:
        if name is None:
            if config is not None:
                raise PluginException('FRIT plugin configuration can only be declared on plugin classes that define a name.')

            return

        if not name:
            raise PluginException('FRIT plugin names must not be empty.')

        if config is not None and not (isinstance(config, type) and is_dataclass(config)):
            raise PluginException('FRIT plugin configuration must be a dataclass type.')

        cls.META = _PluginMeta(
            name=name,
            config=config,
        )

    def __init__(self: Self, config: ConfigT) -> None:
        self.config = config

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
    def plugin_load(self: Self) -> None:
        '''Perform any required setup of the plugin, such as registering its formats.

           This gets called once it is determined that the functionality
           of the plugin is needed, and is called at most once per
           instance.

           Failure MUST be signaled by raising an exception, preferably
           PluginUnavailable if the plugin determined that it cannot
           operate. The plugin SHOULD undo any partial setup before
           raising, as `plugin_unload()` will not be called for it.'''

    def plugin_unload(self: Self) -> None:
        '''Perform any required teardown of the plugin.

           This is called when the interpreter exits, and only if
           `plugin_load()` completed successfully. It is called at most
           once per instance. Exceptions raised from it are logged and
           otherwise ignored.

           The default implementation is a no-op.'''


class FormatRegistry(Protocol):
    '''The part of a format registry used by FormatPlugin.'''

    # The types of format accepted differ between registries.
    def register(self: Self, fmt: Any, /, *, owner: object = None) -> None: ...

    def unregister_owner(self: Self, owner: object, /) -> tuple[str, ...]: ...


class FormatPlugin(FritPlugin):
    '''Base class for plugins that provide formats defined in Python modules.

       Subclasses that are loaded as plugins MUST specify the `kind`,
       `registry`, and `modules` class parameters together with `name`:

       `class MyFormats(FormatPlugin, name='My Formats', kind=PluginKind.ROM, registry=lambda: FORMAT_REGISTRY, modules=('my.formats',)):`

       `kind` is the kind of formats provided, `registry` is called to get
       the registry to register them with, and `modules` lists the
       absolute names of the modules defining them. Each of those modules
       MUST list its formats in a `FORMATS` sequence. When the plugin is
       loaded, the modules are imported in order, and their formats are
       registered in the order they are listed, with the plugin as their
       owner. If loading fails part way through, the formats registered
       before the failure are unregistered again. When the plugin is
       unloaded, all formats it registered are unregistered.

       Format classes are not registered when they are defined, so only
       formats provided by loaded plugins are registered. `format_plugin()`
       creates subclasses for plugin modules that provide many plugins.'''
    __slots__ = ()

    KIND: ClassVar[PluginKind]
    REGISTRY: ClassVar[Callable[[], FormatRegistry]]
    MODULES: ClassVar[tuple[str, ...]]

    def __init_subclass__(
        cls: type[Self],
        /, *,
        name: str | None = None,
        config: type[object] | None = None,
        kind: PluginKind | None = None,
        registry: Callable[[], FormatRegistry] | None = None,
        modules: Sequence[str] = (),
    ) -> None:
        super().__init_subclass__(name=name, config=config)

        if kind is None and registry is None and not modules:
            if name is not None and not hasattr(cls, 'KIND'):
                raise PluginException('Format plugins must specify the kind, registry, and modules class parameters.')

            return

        if kind is None or registry is None or not modules:
            raise PluginException('The kind, registry, and modules class parameters of format plugins must be given together.')

        cls.KIND = kind
        cls.REGISTRY = registry
        cls.MODULES = tuple(modules)

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        return self.KIND is PluginKind.ROM

    @property
    def plugin_provides_patch_formats(self: Self) -> bool:
        return self.KIND is PluginKind.PATCH

    @property
    def plugin_provides_container_formats(self: Self) -> bool:
        return self.KIND is PluginKind.CONTAINER

    @property
    def plugin_provides_dat_formats(self: Self) -> bool:
        return self.KIND is PluginKind.DAT

    def plugin_load(self: Self) -> None:
        cls = type(self)
        registry = cls.REGISTRY()

        try:
            for modname in cls.MODULES:
                for fmt in import_module(modname).FORMATS:
                    registry.register(fmt, owner=self)
        except BaseException:
            registry.unregister_owner(self)
            raise

    def plugin_unload(self: Self) -> None:
        type(self).REGISTRY().unregister_owner(self)


def format_plugin(
    plugin_id: str,
    /, *,
    module: str,
    name: str,
    kind: PluginKind,
    registry: Callable[[], FormatRegistry],
    modules: Sequence[str],
) -> type[FormatPlugin]:
    '''Create a FormatPlugin subclass, for use in the `FRIT_PLUGINS` mapping of a plugin module.

       `plugin_id` is only used to name the class, and `module` is the
       name of the plugin module, which is recorded as the module of the
       class. The other arguments are the class parameters of FormatPlugin.'''
    return cast(type[FormatPlugin], type(
        f'FormatPlugin[{plugin_id}]',
        (FormatPlugin,),
        {'__slots__': (), '__module__': module, '__qualname__': f'FormatPlugin[{plugin_id}]'},
        name=name,
        kind=kind,
        registry=registry,
        modules=tuple(modules),
    ))


@runtime_checkable
class FritPluginModule(Protocol):
    '''Protocol for modules providing FRIT plugins.

       Plugin modules are expected to provide four top level variables:

       - `FRIT_PLUGIN_API_VERSION`: The version of the plugin API that
       the module was written for, as an int. This MUST be equal to
       `PLUGIN_API_VERSION` for the module to be loaded.

       - `FRIT_PLUGINS`: Contains a mapping of plugin IDs to plugin
       classes. Plugin IDs MUST be composed only of ASCII letters,
       ASCII digits, `-`, and `_`, and MUST NOT be empty. Plugin classes
       MUST be non-abstract subclasses of FritPlugin that define their
       own name.
       - `FRIT_PLUGIN_VERSION`: The version of the plugin module, as a
       user-friendly string. This is what gets reported to the user when
       they query the loaded plugins.
       - `FRIT_PLUGIN_MODULE_NAME`: The name of the plugin module, as a
       user-friendly string. This is what gets reported to the user when
       they query the loaded plugins.
       '''
    FRIT_PLUGIN_API_VERSION: int
    # The configuration type varies between plugins, and is checked at runtime against META.config.
    FRIT_PLUGINS: Mapping[str, type[FritPlugin[Any]]]
    FRIT_PLUGIN_VERSION: str
    FRIT_PLUGIN_MODULE_NAME: str


class PluginKind(Enum):
    '''Kinds of functionality that a plugin may provide.'''
    ROM = 'rom'
    PATCH = 'patch'
    CONTAINER = 'container'
    DAT = 'dat'


PLUGIN_ENTRY_POINT_GROUP: Final = 'frit.plugins'
'''Entry point group used by installed distributions to advertise plugin modules. See `discover_plugin_modules()`.'''

_PLUGIN_ID: Final = re.compile(r'[A-Za-z0-9_-]+')

_PROVIDES_PROPERTIES: Final = frozendict({
    PluginKind.ROM: 'plugin_provides_rom_formats',
    PluginKind.PATCH: 'plugin_provides_patch_formats',
    PluginKind.CONTAINER: 'plugin_provides_container_formats',
    PluginKind.DAT: 'plugin_provides_dat_formats',
})


class PluginState(Enum):
    '''States that an initialized plugin may be in.'''
    UNLOADED = 'unloaded'
    '''Initialized, but `plugin_load()` has not been called.'''
    LOADING = 'loading'
    '''`plugin_load()` is currently running.'''
    LOADED = 'loaded'
    '''`plugin_load()` completed successfully.'''
    FAILED = 'failed'
    '''`plugin_load()` raised an exception. The plugin will not be loaded again.'''
    SHUT_DOWN = 'shut down'
    '''The plugin manager was shut down after the plugin was loaded, and `plugin_unload()` has been called.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class PluginModuleInfo:
    '''Information about a plugin module that has been loaded.'''
    module: str
    '''Absolute name of the Python module.'''
    name: str
    '''User-friendly name of the plugin module.'''
    version: str
    '''User-friendly version of the plugin module.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class PluginInfo:
    '''Information about an initialized plugin.'''
    module: str
    '''Absolute name of the Python module that provides the plugin.'''
    plugin_id: str
    '''ID of the plugin within its module.'''
    name: str
    '''User-friendly name of the plugin.'''
    state: PluginState
    '''Current state of the plugin.'''


def _validate_plugin(modname: str, pid: object, plugin: object) -> None:
    '''Check that an entry in the `FRIT_PLUGINS` mapping of a plugin module is valid, raising PluginException if not.'''
    if not isinstance(pid, str) or _PLUGIN_ID.fullmatch(pid) is None:
        raise PluginException(f'Plugin module "{modname}" provides a plugin with an invalid ID: {pid!r}')

    if not isinstance(plugin, type) or not issubclass(plugin, FritPlugin):
        raise PluginException(f'Plugin "{pid}" from "{modname}" is not a FritPlugin subclass.')

    if 'META' not in vars(plugin):
        raise PluginException(f'Plugin "{pid}" from "{modname}" does not define a name.')

    if isabstract(plugin):
        raise PluginException(f'Plugin "{pid}" from "{modname}" does not implement all abstract methods.')


def _build_config(plugin: type[FritPlugin[Any]], values: Mapping[str, Any] | None) -> object:
    '''Construct the configuration for a plugin from the given values.

       Raises PluginException if the plugin does not accept configuration but some was given, and TypeError if the configuration
       dataclass cannot be constructed from the values.'''
    schema = plugin.META.config

    if schema is None:
        if values:
            raise PluginException('the plugin does not accept any configuration')

        return None

    return schema(**(values if values is not None else frozendict()))


class PluginManager:
    '''Tracks plugin modules and the plugins they provide.

       All methods are thread-safe. Most code should use the module-level
       functions, which operate on `PLUGIN_MANAGER`, instead of creating
       additional instances.

       Default modules, such as those providing the built-in formats, are
       added with `add_default_module()`, and are loaded without
       configuration the first time plugins are loaded, unless they were
       already loaded explicitly or were disabled with `disable_module()`.
       This lets frontends configure or disable them first.'''
    __slots__ = (
        '_closed',
        '_defaults',
        '_disabled',
        '_load_order',
        '_lock',
        '_modules',
        '_plugins',
        '_states',
    )

    def __init__(self: Self) -> None:
        self._closed = False
        self._defaults: list[str] = list()
        self._disabled: set[str] = set()
        self._load_order: list[tuple[str, str]] = list()
        self._lock = RLock()
        self._modules: dict[str, FritPluginModule] = dict()
        self._plugins: dict[tuple[str, str], FritPlugin] = dict()
        self._states: dict[tuple[str, str], PluginState] = dict()

    def load_plugin_module(
        self: Self,
        modname: str,
        config: Mapping[str, Mapping[str, Any]] = frozendict(),
        exclude: Collection[str] = (),
    ) -> None:
        '''Import a plugin module and initialize the plugins it provides.

           The module name MUST be an absolute module name. `config` maps
           plugin IDs to the keyword arguments used to initialize that
           plugin, and plugins whose IDs are in `exclude` are not
           initialized. Loading a module that is already loaded does
           nothing.

           PluginException is raised, and nothing from the module is
           registered, if the module is not a valid plugin module. This
           includes any plugin ID or plugin class in `FRIT_PLUGINS` being
           invalid. It is also raised if the module was disabled with
           `disable_module()`.'''
        with self._lock:
            self._check_open()

            if modname in self._modules:
                return

            if modname in self._disabled:
                raise PluginException(f'Plugin module "{modname}" is disabled.')

            _LOGGER.info(f'Loading plugin module: {modname}')

            ref = import_module(modname)

            if not isinstance(ref, FritPluginModule):
                _LOGGER.error(f'"{modname}" is not a FRIT plugin module.')
                raise PluginException(f'Requested plugin module "{modname}" is not a FRIT plugin module.')

            _LOGGER.info(f'Plugin module: {ref.FRIT_PLUGIN_MODULE_NAME} ({ref.FRIT_PLUGIN_VERSION})')

            api_version = ref.FRIT_PLUGIN_API_VERSION

            if type(api_version) is not int or api_version != PLUGIN_API_VERSION:
                raise PluginException(
                    f'Plugin module "{modname}" requires plugin API version {api_version!r}, but version {PLUGIN_API_VERSION} is provided.',
                )

            for pid, plugin in ref.FRIT_PLUGINS.items():
                _validate_plugin(modname, pid, plugin)

            for pid in (set(config) | set(exclude)) - set(ref.FRIT_PLUGINS):
                _LOGGER.warning(f'Plugin module "{modname}" does not provide a plugin with ID "{pid}".')

            self._modules[modname] = ref

            for pid, plugin in ref.FRIT_PLUGINS.items():
                if pid in exclude:
                    _LOGGER.info(f'Skipping {plugin.META.name} ({pid}) from {ref.FRIT_PLUGIN_MODULE_NAME}')
                    continue

                _LOGGER.debug(f'Initializing {plugin.META.name} ({pid}) from {ref.FRIT_PLUGIN_MODULE_NAME}')

                try:
                    plugin_config = _build_config(plugin, config.get(pid))
                except (PluginException, TypeError) as e:
                    _LOGGER.error(f'Invalid configuration for plugin {pid} from {modname}: {e}')
                    continue

                try:
                    pref = plugin(plugin_config)
                except PluginUnavailable as e:
                    _LOGGER.info(f'Plugin {pid} from {modname} is unavailable: {e}')
                    continue
                except Exception:
                    _LOGGER.exception(f'Exception encountered while initializing plugin {pid} from {modname}')
                    continue

                self._plugins[(modname, pid)] = pref
                self._states[(modname, pid)] = PluginState.UNLOADED

            _LOGGER.debug(f'Finished loading plugin module: {ref.FRIT_PLUGIN_MODULE_NAME}')

    @property
    def default_modules(self: Self) -> tuple[str, ...]:
        '''The default plugin modules, in the order they were added.'''
        with self._lock:
            return tuple(self._defaults)

    def add_default_module(self: Self, modname: str) -> None:
        '''Add a plugin module to load without configuration when plugins are first loaded.

           Adding a module that was already added does nothing. See the
           class docstring for when default modules are loaded.'''
        with self._lock:
            if modname not in self._defaults:
                self._defaults.append(modname)

    def disable_module(self: Self, modname: str) -> None:
        '''Prevent a plugin module from being loaded, including as a default module.

           PluginException is raised if the module is already loaded.'''
        with self._lock:
            if modname in self._modules:
                raise PluginException(f'Plugin module "{modname}" is already loaded.')

            self._disabled.add(modname)

    def load_default_modules(self: Self) -> None:
        '''Load the default modules that are neither loaded nor disabled, in the order they were added.

           This is called by `load_plugins()`. A default module that
           cannot be loaded is logged and disabled, so that it is not
           tried again.'''
        with self._lock:
            self._check_open()

            for modname in tuple(self._defaults):
                if modname in self._modules or modname in self._disabled:
                    continue

                try:
                    self.load_plugin_module(modname)
                except Exception:
                    _LOGGER.exception(f'Exception encountered while loading default plugin module {modname}')
                    self._disabled.add(modname)

    def load_plugins(self: Self, *kinds: PluginKind) -> None:
        '''Load every unloaded plugin that provides any of the given kinds of functionality.

           A plugin is loaded completely, including functionality of
           kinds that were not asked for. Whether a plugin provides a
           given kind is checked each time this is called, so a plugin
           that did not provide a kind earlier may be loaded by a later
           call.

           This may be called again from within a `plugin_load()` hook,
           in which case the plugin being loaded is skipped. Default
           modules are loaded first, with `load_default_modules()`.'''
        with self._lock:
            self._check_open()
            self.load_default_modules()

            for ident, plugin in tuple(self._plugins.items()):
                if self._states[ident] is not PluginState.UNLOADED:
                    continue

                modname, pid = ident

                try:
                    if not any(getattr(plugin, _PROVIDES_PROPERTIES[kind]) for kind in kinds):
                        continue

                    _LOGGER.info(f'Loading plugin {pid} from {modname}')
                    # Mark the plugin first, so that a call made while plugin_load() runs, such as by a registry the
                    # plugin registers formats with, does not load it again.
                    self._states[ident] = PluginState.LOADING
                    plugin.plugin_load()
                except PluginUnavailable as e:
                    _LOGGER.info(f'Plugin {pid} from {modname} is unavailable: {e}')
                    self._states[ident] = PluginState.FAILED
                except Exception:
                    _LOGGER.exception(f'Exception encountered while loading plugin {pid} from {modname}')
                    self._states[ident] = PluginState.FAILED
                else:
                    self._states[ident] = PluginState.LOADED
                    self._load_order.append(ident)

    def shutdown(self: Self) -> None:
        '''Unload every loaded plugin, in the reverse of the order they were loaded in.

           This is called automatically for `PLUGIN_MANAGER` when the
           interpreter exits. Once it has been called, no further plugin
           modules or plugins can be loaded with this manager, and calling
           it again does nothing.'''
        with self._lock:
            if self._closed:
                return

            self._closed = True

            for ident in reversed(self._load_order):
                modname, pid = ident
                _LOGGER.debug(f'Unloading plugin {pid} from {modname}')

                try:
                    self._plugins[ident].plugin_unload()
                except Exception:
                    _LOGGER.exception(f'Exception encountered while unloading plugin {pid} from {modname}')

                self._states[ident] = PluginState.SHUT_DOWN

    @property
    def closed(self: Self) -> bool:
        '''Whether `shutdown()` has been called.'''
        return self._closed

    def _check_open(self: Self) -> None:
        '''Raise PluginException if the manager has been shut down.'''
        if self._closed:
            raise PluginException('The plugin manager has been shut down.')

    def modules(self: Self) -> tuple[PluginModuleInfo, ...]:
        '''Return information about every loaded plugin module, in the order they were loaded.'''
        with self._lock:
            return tuple(
                PluginModuleInfo(module=modname, name=ref.FRIT_PLUGIN_MODULE_NAME, version=ref.FRIT_PLUGIN_VERSION)
                for modname, ref in self._modules.items()
            )

    def plugins(self: Self) -> tuple[PluginInfo, ...]:
        '''Return information about every initialized plugin, in the order they were initialized.'''
        with self._lock:
            return tuple(
                PluginInfo(module=ident[0], plugin_id=ident[1], name=plugin.META.name, state=self._states[ident])
                for ident, plugin in self._plugins.items()
            )


def discover_plugin_modules() -> tuple[str, ...]:
    '''Return the names of the plugin modules advertised by installed distributions, sorted and without duplicates.

       Distributions advertise plugin modules with entry points in the
       `PLUGIN_ENTRY_POINT_GROUP` group, whose values MUST be absolute
       module names without an object reference, for example:

       `[project.entry-points."frit.plugins"]`
       `my-plugins = "my_package.frit_plugins"`

       The entry point names are ignored. Entry points that refer to an
       object within a module are logged and skipped. The modules are not
       imported; pass the names to `load_plugin_module()` to load them.'''
    modules = set()

    for ep in entry_points(group=PLUGIN_ENTRY_POINT_GROUP):
        if ':' in ep.value:
            _LOGGER.warning(f'Ignoring plugin entry point "{ep.name}" ({ep.value}): it must refer to a module, not an object.')
            continue

        modules.add(ep.module)

    return tuple(sorted(modules))


#: The plugin modules providing the built-in formats of frit.core, in the order they are loaded.
BUILTIN_MODULES: Final = (
    'frit.core.file.container',
    'frit.core.file.patch',
    'frit.core.formats',
)

PLUGIN_MANAGER: Final = PluginManager()
'''The plugin manager used by the module-level functions. It is shut down automatically when the interpreter exits.

   The plugin modules in `BUILTIN_MODULES` are added to it as default modules.'''

for _modname in BUILTIN_MODULES:
    PLUGIN_MANAGER.add_default_module(_modname)

atexit.register(PLUGIN_MANAGER.shutdown)


def load_plugin_module(
    modname: str,
    config: Mapping[str, Mapping[str, Any]] = frozendict(),
    exclude: Collection[str] = (),
) -> None:
    '''Load a plugin module using `PLUGIN_MANAGER`. See `PluginManager.load_plugin_module()`.'''
    PLUGIN_MANAGER.load_plugin_module(modname, config, exclude)


def load_plugins(*kinds: PluginKind) -> None:
    '''Load plugins using `PLUGIN_MANAGER`. See `PluginManager.load_plugins()`.'''
    PLUGIN_MANAGER.load_plugins(*kinds)


__all__: Final = (
    'BUILTIN_MODULES',
    'PLUGIN_API_VERSION',
    'PLUGIN_ENTRY_POINT_GROUP',
    'PLUGIN_MANAGER',
    'FritPlugin',
    'FormatPlugin',
    'FormatRegistry',
    'FritPluginModule',
    'PluginException',
    'PluginInfo',
    'PluginKind',
    'PluginManager',
    'PluginModuleInfo',
    'PluginState',
    'PluginUnavailable',
    'discover_plugin_modules',
    'format_plugin',
    'load_plugin_module',
    'load_plugins',
)
