# Copyright (c) 2025-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Plugin API and support code for FRIT.'''

import atexit
import logging
import re

from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from types import ModuleType
from typing import Any, ClassVar, Final, Protocol, Self, cast, runtime_checkable
lazy from importlib import import_module
lazy from importlib.metadata import entry_points
lazy from inspect import isabstract
lazy from threading import Lock, RLock
lazy from weakref import ref as weakref

from .types.exceptions import FRITException
lazy from .types.options import OptionValue
lazy from .types.warnings import PluginWarning
lazy from .util import warn_with_cause

_LOGGER: Final = logging.getLogger(__name__)

PLUGIN_API_VERSION: Final = (1, 8)
'''Major and minor version of the plugin API provided by this module.

   Breaking changes increment the major and reset the minor to zero, and require a frit.core major release.
   Backwards-compatible additions increment the minor and require at least a frit.core minor release.'''

_MAX_PLUGIN_API_MINOR: Final = 2**32 - 1


class PluginException(FRITException):
    '''Raised when there is an issue defining, loading, or unloading a plugin.'''
    __slots__ = ()


class PluginUnavailable(PluginException):
    '''Used to signal that a plugin cannot operate, and thus is not available.'''
    __slots__ = ()


_PLUGIN_ID: Final = re.compile(r'[A-Za-z0-9_-]+')


@dataclass(kw_only=True, frozen=True, slots=True)
class PluginRef:
    '''Reference to a plugin provided by a plugin module, used to declare dependencies between plugins.'''
    module: str
    '''Absolute name of the plugin module providing the plugin.'''
    plugin_id: str
    '''ID of the plugin in the `FRIT_PLUGINS` mapping of that module.'''

    def __str__(self: Self) -> str:
        return f'{self.module}:{self.plugin_id}'


@dataclass(kw_only=True, frozen=True, slots=True)
class _PluginMeta:
    '''Metadata for a FRIT plugin.

       This is used as the META property on a FritPlugin subclass based on the __init_subclass__ parameters. See the docstring for FritPlugin
       for info on what the properties mean.'''
    name: str
    config: type[object] | None
    requires: tuple[PluginRef, ...] = ()
    config_requirements: frozendict[str, str] = frozendict()


class ROMInfoCacheAction(Enum):
    '''What a format plugin version transition invalidates in a cached ROM report.'''

    KEEP = 'keep'
    REFRESH_METADATA = 'refresh-metadata'
    REFRESH_ALL = 'refresh-all'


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
       Each field of the configuration dataclass SHOULD be documented for users with the `doc` argument of `dataclasses.field()`,
       which frontends show to users configuring the plugin, so it describes the option as it is written in configuration files.

       Plugins MAY declare `config_requirements` as a mapping from configuration field names to user-facing descriptions of the
       functionality that is unavailable when each option is omitted. These declarations are available on `META.config_requirements`.
       See `PluginManager.plugins()` for information about which options were explicitly supplied. Use dataclass defaults to allow
       the plugin to initialize without these options.

       Plugins that need other plugins to be loaded before them MUST list them in the `requires` class parameter alongside the name:

       `class MyPlugin(FritPlugin, name='My Custom Plugin', requires=(PluginRef(module='other.plugins', plugin_id='other'),)):`

       Base classes for kinds of plugins MAY add metadata of their own by subclassing `_PluginMeta`, as format classes do with
       their metadata classes. They pass the subclass as the `meta` class parameter, together with the values of its additional
       fields as further keyword arguments, which are given to it when it is constructed for `META`. Like the other class
       parameters, these are only used for classes that define a name, and are ignored for other classes, so that base
       classes MAY always pass them on.

       Required plugins are always loaded before the plugin, whatever functionality they provide, and a plugin is unloaded whenever any
       plugin it requires is unloaded. See `PluginManager` for how dependencies are resolved.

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
       checked again each time FRIT looks for plugins to load, or on another plugin requiring it. Every plugin listed in `requires` is
       loaded before `plugin_load()` is called. If `plugin_load()` raises an exception, the plugin is marked as failed, any formats it
       registered are unregistered, and it is not loaded again unless it is reloaded.
       - When the plugin is unloaded, `plugin_unload()` is called. This happens when the plugin, or a plugin it requires, is unloaded or
       reloaded, and when the interpreter exits, in which case plugins are unloaded in the reverse of the order they were loaded in.

       Each hook is called at most once per plugin instance, and `plugin_unload()` is only called if `plugin_load()` completed
       successfully. The same plugin class may be instantiated again after an earlier instance is unloaded, for example to apply new
       configuration or after a plugin it requires is reloaded. At most one instance per plugin ID is live at any time.

       A default `__init__()` is provided that saves the configuration it gets passed in `self.config`.

       Several plugin managers, each with their own instance of a plugin, may exist at once. Plugins MUST NOT keep state derived
       from their configuration in module or class variables, where it would be shared between them. Code that needs such state
       SHOULD get the loaded plugin from the plugin manager active in its context instead, with
       `active_plugin_manager().loaded_plugin()`, and read it from that.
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
        requires: Sequence[PluginRef] = (),
        config_requirements: Mapping[str, str] = frozendict(),
        meta: type[_PluginMeta] = _PluginMeta,
        **kwargs: Any,
    ) -> None:
        if name is None:
            if config is not None:
                raise PluginException('FRIT plugin configuration can only be declared on plugin classes that define a name.')

            if requires:
                raise PluginException('FRIT plugin dependencies can only be declared on plugin classes that define a name.')

            if config_requirements:
                raise PluginException('FRIT plugin configuration requirements can only be declared on plugin classes that define a name.')

            return

        if not name:
            raise PluginException('FRIT plugin names must not be empty.')

        if config is not None and not (isinstance(config, type) and is_dataclass(config)):
            raise PluginException('FRIT plugin configuration must be a dataclass type.')

        if config_requirements:
            if config is None:
                raise PluginException('FRIT plugin configuration requirements need a configuration dataclass.')

            options = {option.name for option in fields(config) if option.init}

            for option, description in config_requirements.items():
                if option not in options:
                    raise PluginException(f'Unknown FRIT plugin configuration option in config_requirements: {option!r}.')

                if not isinstance(description, str) or not description.strip():
                    raise PluginException(f'FRIT plugin configuration requirement {option!r} must have a description.')

        for ref in requires:
            if not isinstance(ref, PluginRef):
                raise PluginException(f'FRIT plugin dependencies must be PluginRef instances, not {ref!r}.')

            if not isinstance(ref.module, str) or not ref.module or not isinstance(ref.plugin_id, str) \
                    or _PLUGIN_ID.fullmatch(ref.plugin_id) is None:
                raise PluginException(f'Invalid FRIT plugin dependency: {ref!r}')

        if len(set(requires)) != len(requires):
            raise PluginException('FRIT plugin dependencies must not be listed more than once.')

        cls.META = meta(
            name=name,
            config=config,
            requires=tuple(requires),
            config_requirements=frozendict(config_requirements),
            **kwargs,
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

    @property
    def plugin_provides_naming_formats(self: Self) -> bool:
        '''Indicates whether the plugin registers filename parsers when loaded.'''
        return False

    @property
    def plugin_provides_databases(self: Self) -> bool:
        '''Indicates whether the plugin manages a database, as a subclass of `frit.core.dat.plugin.DatabasePlugin`.'''
        return False

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        '''Decide whether a cached contribution remains valid after a version change.

           Built-in plugins default to KEEP. Other plugins default to
           REFRESH_ALL. KEEP promises that detection,
           metadata, and hash inputs are unchanged for this format.
           REFRESH_METADATA also requires unchanged detection and hash inputs,
           including component identities. For patch and container plugins,
           use REFRESH_ALL for changes that can affect the ROM bytes.
        '''
        module = type(self).__module__
        if any(module == builtin or module.startswith(f'{builtin}.') for builtin in BUILTIN_MODULES):
            return ROMInfoCacheAction.KEEP
        return ROMInfoCacheAction.REFRESH_ALL

    @abstractmethod
    def plugin_load(self: Self) -> None:
        '''Perform any required setup of the plugin, such as registering its formats.

           This gets called once it is determined that the functionality
           of the plugin is needed, and is called at most once per
           instance. Every plugin listed in `requires` is loaded when it
           is called.

           Failure MUST be signaled by raising an exception, preferably
           PluginUnavailable if the plugin determined that it cannot
           operate. The plugin SHOULD undo any partial setup before
           raising, as `plugin_unload()` will not be called for it. Formats
           it registered with itself as their owner are unregistered from
           the registries the plugin manager tracks either way.'''

    def plugin_unload(self: Self) -> None:
        '''Perform any required teardown of the plugin.

           This is called when the plugin is unloaded, which happens when it
           or a plugin it requires is unloaded or reloaded, and when the
           interpreter exits. It is only called if `plugin_load()` completed
           successfully, and at most once per instance. It MUST undo
           everything `plugin_load()` did. Exceptions raised from it are
           reported with a PluginWarning, or logged when the plugin manager
           is shut down, and otherwise ignored, and formats the plugin registered
           with itself as their owner are unregistered from the registries
           the plugin manager tracks afterwards either way.

           The default implementation is a no-op.'''


class TrackedRegistry(Protocol):
    '''The part of a format registry used by PluginManager to clean up after plugins.'''

    def unregister_owner(self: Self, owner: object, /) -> tuple[str, ...]: ...


class FormatRegistry(TrackedRegistry, Protocol):
    '''The part of a format registry used by FormatPlugin.'''

    # The types of format accepted differ between registries.
    # Registries that support the `preferred_extensions` option also accept a `preferred_extension` keyword argument. It is not part of
    # the protocol, so that registries written for plugin API 1.1 still match it, and is only passed if the user configured the option.
    def register(self: Self, fmt: Any, /, *, owner: object = None, priority: int | None = None) -> None: ...


#: Metadata marking a field of a plugin configuration dataclass that holds a path, or a sequence of paths. Frontends
#: resolve relative paths given for such fields in a configuration file against the directory of that file.
PATH_OPTION: Final = frozendict({'frit.path': True})


def path_options(schema: type, /) -> frozenset[str]:
    '''Return the names of the fields of a plugin configuration dataclass that are marked with `PATH_OPTION`.'''
    return frozenset(f.name for f in fields(schema) if f.metadata.get('frit.path')) if is_dataclass(schema) else frozenset()


def _conversion_options(fmt_id: object, options: object) -> frozendict[str, OptionValue]:
    '''Check the types of the conversion options configured for a format, and return them in an immutable form.

       Which options the format has is only checked once the formats of the plugin are known.'''
    if not isinstance(fmt_id, str):
        raise TypeError(f'conversion must be keyed by format ID, not {fmt_id!r}')

    if not isinstance(options, Mapping):
        raise TypeError(f'the conversion options of format {fmt_id} must be a mapping of option names to values, not {options!r}')

    ret: dict[str, OptionValue] = {}

    for name, value in options.items():
        if not isinstance(name, str):
            raise TypeError(f'the conversion options of format {fmt_id} must be keyed by option name, not {name!r}')

        if isinstance(value, (bool, int, str)):
            ret[name] = value
        elif isinstance(value, Sequence) and not isinstance(value, bytes) and all(isinstance(item, str) for item in value):
            ret[name] = tuple(value)
        else:
            raise TypeError(
                f'the conversion option {name!r} of format {fmt_id} must be a boolean, integer, string, or list of strings, not {value!r}',
            )

    return frozendict(ret)


@dataclass(kw_only=True, frozen=True, slots=True)
class FormatPluginConfig:
    '''Configuration accepted by format plugins that do not declare their own configuration.'''
    # Formats that are not listed are registered under the priority they define in `META.priority` (or `_PRIO` for naming parsers).
    priorities: Mapping[str, int] = field(default=frozendict(), doc=(
        'Autodetection priorities of formats provided by the plugin, keyed by canonical format ID, replacing the priorities '
        'they normally have. Formats with a lower priority are checked first.'
    ))
    # Formats that are not listed are registered with the extension they define in `META.preferred_extension`.
    preferred_extensions: Mapping[str, str] = field(default=frozendict(), doc=(
        'File extensions, including the leading dot, to use when choosing the names of files written in formats provided by the '
        'plugin, keyed by canonical format ID, replacing the extensions they normally get. Filename parsers do not accept this.'
    ))
    # Options that are not listed have the default declared by the converter of the format.
    conversion: Mapping[str, Mapping[str, OptionValue]] = field(default=frozendict(), doc=(
        'Options to use when converting ROMs to formats provided by the plugin, keyed by canonical format ID, unless others are '
        'given for a conversion. Each is a mapping of the conversion options listed by `frit rom format info` to their values.'
    ))

    def __post_init__(self: Self) -> None:
        from .types.format import PRIORITY_LAST_RESORT

        if not isinstance(self.priorities, Mapping):
            raise TypeError(f'priorities must be a mapping of format IDs to integers, not {self.priorities!r}')

        for fmt_id, priority in self.priorities.items():
            if not isinstance(fmt_id, str):
                raise TypeError(f'priorities must be keyed by format ID, not {fmt_id!r}')

            if isinstance(priority, bool) or not isinstance(priority, int):
                raise TypeError(f'the priority of format {fmt_id} must be an integer, not {priority!r}')
            if priority > PRIORITY_LAST_RESORT:
                raise ValueError(f'the priority of format {fmt_id} must be at most {PRIORITY_LAST_RESORT}, not {priority}')

        object.__setattr__(self, 'priorities', frozendict(self.priorities))

        if not isinstance(self.preferred_extensions, Mapping):
            raise TypeError(f'preferred_extensions must be a mapping of format IDs to file extensions, not {self.preferred_extensions!r}')

        for fmt_id, extension in self.preferred_extensions.items():
            if not isinstance(fmt_id, str):
                raise TypeError(f'preferred_extensions must be keyed by format ID, not {fmt_id!r}')

            if not isinstance(extension, str):
                raise TypeError(f'the preferred extension of format {fmt_id} must be a string, not {extension!r}')

        object.__setattr__(self, 'preferred_extensions', frozendict(self.preferred_extensions))

        if not isinstance(self.conversion, Mapping):
            raise TypeError(f'conversion must be a mapping of format IDs to conversion options, not {self.conversion!r}')

        object.__setattr__(self, 'conversion', frozendict({
            fmt_id: _conversion_options(fmt_id, options) for fmt_id, options in self.conversion.items()
        }))

    def conversion_defaults(
        self: Self, fmt: Any, source: Any = None, options: Mapping[str, object] = frozendict(), /,
    ) -> Mapping[str, OptionValue]:
        '''Return the configured options for converting to `fmt`, which is a ROM format provided by the plugin.

           `source` is the ROM being converted, or None to only get the
           options that do not depend on it. `options` holds the options
           given for the conversion, which override the returned ones.

           Plugins MAY override this to support other ways of configuring
           conversion options.'''
        return self.conversion.get(fmt.META.id, frozendict())


@dataclass(frozen=True, kw_only=True, slots=True)
class _FormatDeclaration:
    registry: FormatRegistry
    formats: tuple[Any, ...]


_FORMAT_IMPORTS: Final[ContextVar[Mapping[type[FormatPlugin[Any]], _FormatDeclaration | Exception | None] | None]] = ContextVar(
    'frit.core.plugin.format_imports', default=None,
)


def _import_complete_module(name: str) -> ModuleType | None:
    module = import_module(name)
    # CPython can return a partially initialized module to its initializer or
    # during a cross-thread import cycle. Its declarations are not ready to use.
    return None if getattr(module.__spec__, '_initializing', False) else module


def _read_format_classes(cls: type[FormatPlugin[Any]]) -> tuple[Any, ...] | None:
    formats = []
    for name in cls.MODULES:
        module = _import_complete_module(name)
        if module is None:
            return None
        formats.extend(module.FORMATS)
    return tuple(formats)


def _read_formats(cls: type[FormatPlugin[Any]]) -> _FormatDeclaration | None:
    formats = _read_format_classes(cls)
    return None if formats is None else _FormatDeclaration(registry=cls.REGISTRY(), formats=formats)


def _format_id(kind: PluginKind, fmt: Any) -> str:
    return cast(str, fmt.ID if kind is PluginKind.NAMING else fmt.META.id)


def _check_priority_ids(kind: PluginKind, configured: set[str], formats: tuple[Any, ...]) -> None:
    if configured and (unknown := configured.difference(_format_id(kind, fmt) for fmt in formats)):
        raise PluginException(f'Priorities given for formats not provided by the plugin: {", ".join(sorted(unknown))}')


def _check_preferred_extensions(kind: PluginKind, configured: Mapping[str, str], formats: tuple[Any, ...]) -> None:
    if not configured:
        return

    if kind is PluginKind.NAMING:
        raise PluginException('Preferred extensions cannot be given for filename parsers.')

    provided = {_format_id(kind, fmt): fmt for fmt in formats}

    if unknown := configured.keys() - provided.keys():
        raise PluginException(f'Preferred extensions given for formats not provided by the plugin: {", ".join(sorted(unknown))}')

    for fmt_id, extension in configured.items():
        if extension not in (allowed := provided[fmt_id].META.output_extensions):
            choices = f'must be one of {", ".join(sorted(allowed))}' if allowed else 'cannot be set'
            raise PluginException(f'The preferred extension of format {fmt_id} {choices}, not {extension!r}')


def validate_format_priorities(plugin: type[FormatPlugin[Any]], config: object, /) -> None:
    '''Check configured priority IDs against the plugin's formats without registering them.'''
    configured = set(getattr(config, 'priorities', frozendict()))
    if not configured:
        return

    formats = _read_format_classes(plugin)
    if formats is None:
        raise PluginException('Format declarations are still being imported.')
    _check_priority_ids(plugin.KIND, configured, formats)


def _check_conversion_options(kind: PluginKind, configured: Mapping[str, Mapping[str, OptionValue]], formats: tuple[Any, ...]) -> None:
    if not configured:
        return

    if kind is not PluginKind.ROM:
        raise PluginException('Conversion options can only be given for ROM formats.')

    provided = {_format_id(kind, fmt): fmt for fmt in formats}

    if unknown := configured.keys() - provided.keys():
        raise PluginException(f'Conversion options given for formats not provided by the plugin: {", ".join(sorted(unknown))}')

    for fmt_id, options in configured.items():
        # Compound formats have no converter.
        converter = getattr(provided[fmt_id].META, 'converter', None)

        if not converter:
            raise PluginException(f'Conversion options given for format {fmt_id}, which other formats cannot be converted to')

        try:
            converter.check_options(options)
        except (TypeError, ValueError) as exc:
            raise PluginException(f'Invalid conversion options for format {fmt_id}: {exc}') from exc


def validate_format_options(plugin: type[FormatPlugin[Any]], config: object, /) -> None:
    '''Check the configured priorities, preferred extensions, and conversion options against the plugin's formats.

       The formats are not registered.'''
    validate_format_priorities(plugin, config)
    extensions: Mapping[str, str] = getattr(config, 'preferred_extensions', frozendict())
    conversion: Mapping[str, Mapping[str, OptionValue]] = getattr(config, 'conversion', frozendict())
    if not extensions and not conversion:
        return

    formats = _read_format_classes(plugin)
    if formats is None:
        raise PluginException('Format declarations are still being imported.')
    _check_preferred_extensions(plugin.KIND, extensions, formats)
    _check_conversion_options(plugin.KIND, conversion, formats)


class FormatPlugin[ConfigT = FormatPluginConfig | None](FritPlugin[ConfigT]):
    '''Base class for plugins that provide formats defined in Python modules.

       Subclasses that are loaded as plugins MUST specify the `kind`,
       `registry`, and `modules` class parameters together with `name`:

       `class MyFormats(FormatPlugin, name='My Formats', kind=PluginKind.ROM, registry=lambda: FORMAT_REGISTRY, modules=('my.formats',)):`

       `requires` and `config_requirements` MAY also be given, as for FritPlugin.

       `kind` is the kind of formats provided, `registry` is called to get
       the registry to register them with, and `modules` lists the
       absolute names of the modules defining them. Each of those modules
       MUST list its formats in a `FORMATS` sequence. When the plugin is
       loaded, it imports the modules and registers their formats with
       the plugin as their owner. If loading fails part way through,
       the formats registered before the failure are unregistered again.
       Unloading the plugin unregisters all formats it registered.

       File formats MUST produce the same set of matches for a file
       regardless of plugin load or format registration order, given the
       same plugins and configuration. Tied matches at the same priority
       MAY appear in any relative order.

       Format plugins accept a `priorities` configuration option, mapping
       the IDs of formats provided by the plugin to the priorities to
       register them under instead of the priority each format defines in
       `META.priority` (or `_PRIO` for naming parsers). Formats are matched by ID only, not by alias. If
       it lists an ID that is not the ID of a format provided by the
       plugin, loading the plugin fails with PluginException. Subclasses
       that do not declare their own configuration use FormatPluginConfig.
       Subclasses that declare their own configuration MAY support the
       option by giving their configuration dataclass a `priorities` field
       holding a mapping of format IDs to ints.

       The `preferred_extensions` configuration option works in the same
       way. It maps format IDs to the extension to prefer for files
       written in each format, instead of the one the format defines in
       `META.preferred_extension`. Loading the plugin also fails if an
       extension is not one of the output extensions of its format, or if
       the option is used for a filename parsing plugin. Configuration
       dataclasses that do not have the field keep working.

       Format classes are not registered when they are defined, so only
       formats provided by loaded plugins are registered. `format_plugin()`
       creates subclasses for plugin modules that provide many plugins.

       For filename parsers, use PluginKind.NAMING and NameInfoRegistry.
       Their IDs are read from ID instead of META.id, and their default
       priorities are read by the registry from _PRIO instead of META.priority.'''
    __slots__ = ()

    KIND: ClassVar[PluginKind]
    REGISTRY: ClassVar[Callable[[], FormatRegistry]]
    MODULES: ClassVar[tuple[str, ...]]

    def __init_subclass__(
        cls: type[Self],
        /, *,
        name: str | None = None,
        config: type[object] | None = None,
        requires: Sequence[PluginRef] = (),
        config_requirements: Mapping[str, str] = frozendict(),
        kind: PluginKind | None = None,
        registry: Callable[[], FormatRegistry] | None = None,
        modules: Sequence[str] = (),
        **kwargs: Any,
    ) -> None:
        if name is not None and config is None:
            config = FormatPluginConfig

        super().__init_subclass__(name=name, config=config, requires=requires, config_requirements=config_requirements, **kwargs)

        if kind is None and registry is None and not modules:
            if name is not None and not hasattr(cls, 'KIND'):
                raise PluginException('Format plugins must specify the kind, registry, and modules class parameters.')

            return

        if kind is None or registry is None or not modules:
            raise PluginException('The kind, registry, and modules class parameters of format plugins must be given together.')

        if kind is PluginKind.DATABASE:
            raise PluginException('Databases are provided by database plugins, not format plugins.')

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

    @property
    def plugin_provides_naming_formats(self: Self) -> bool:
        return self.KIND is PluginKind.NAMING

    def plugin_load(self: Self) -> None:
        cls = type(self)
        prepared = _FORMAT_IMPORTS.get()
        declaration = _read_formats(cls) if prepared is None else prepared[cls]
        if isinstance(declaration, Exception):
            raise declaration
        if declaration is None:
            raise PluginException('Format declarations are still being imported.')

        registry = declaration.registry
        priorities: Mapping[str, int] = getattr(self.config, 'priorities', frozendict())
        extensions: Mapping[str, str] = getattr(self.config, 'preferred_extensions', frozendict())
        try:
            _check_priority_ids(cls.KIND, set(priorities), declaration.formats)
            _check_preferred_extensions(cls.KIND, extensions, declaration.formats)
            _check_conversion_options(cls.KIND, getattr(self.config, 'conversion', frozendict()), declaration.formats)
            for fmt in declaration.formats:
                # Registries written for older versions of the plugin API do not accept every option.
                options: dict[str, Any] = {}
                if priorities:
                    options['priority'] = priorities.get(_format_id(cls.KIND, fmt))
                if extensions:
                    options['preferred_extension'] = extensions.get(_format_id(cls.KIND, fmt))
                registry.register(fmt, owner=self, **options)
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
    requires: Sequence[PluginRef] = (),
    config_requirements: Mapping[str, str] = frozendict(),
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
        requires=tuple(requires),
        config_requirements=config_requirements,
        kind=kind,
        registry=registry,
        modules=tuple(modules),
    ))


@runtime_checkable
class FritPluginModule(Protocol):
    '''Protocol for modules providing FRIT plugins.

       - `FRIT_PLUGIN_API_MIN_VERSION`: The minimum API version required, inclusive. A bare major implies minor zero.
       - `FRIT_PLUGIN_API_MAX_VERSION`: The optional maximum API version supported, inclusive. A bare major implies
         the largest minor (2**32 - 1). If omitted, it defaults to the minimum's major and the largest minor.
       - `FRIT_PLUGINS`: A mapping of plugin IDs to plugin classes, or a function taking the host API major and minor
         as two positional arguments and returning that mapping. IDs MUST contain only ASCII letters, ASCII digits,
         `-`, and `_`, and MUST NOT be empty. Classes MUST be concrete subclasses of FritPlugin that define their own name.
       - `FRIT_PLUGIN_VERSION`: The user-facing version of the module.
       - `FRIT_PLUGIN_MODULE_NAME`: The display name of the module.
       '''
    FRIT_PLUGIN_API_MIN_VERSION: int | tuple[int, int]
    # The configuration type varies between plugins and is checked at runtime against META.config.
    FRIT_PLUGINS: Mapping[str, type[FritPlugin[Any]]] | Callable[[int, int], Mapping[str, type[FritPlugin[Any]]]]
    FRIT_PLUGIN_VERSION: str
    FRIT_PLUGIN_MODULE_NAME: str


@dataclass(kw_only=True, frozen=True, slots=True)
class ValidatedPluginModule:
    '''Plugin module metadata and its resolved declarations for the host API version.'''

    FRIT_PLUGIN_MODULE_NAME: str
    FRIT_PLUGIN_VERSION: str
    FRIT_PLUGINS: Mapping[str, type[FritPlugin[Any]]]


class PluginKind(Enum):
    '''Kinds of functionality that a plugin may provide.'''
    ROM = 'rom'
    PATCH = 'patch'
    CONTAINER = 'container'
    DAT = 'dat'
    NAMING = 'naming'
    DATABASE = 'database'


PLUGIN_ENTRY_POINT_GROUP: Final = 'frit.plugins'
'''Entry point group used by installed distributions to advertise plugin modules. See `discover_plugin_modules()`.'''

_PROVIDES_PROPERTIES: Final = frozendict({
    PluginKind.ROM: 'plugin_provides_rom_formats',
    PluginKind.PATCH: 'plugin_provides_patch_formats',
    PluginKind.CONTAINER: 'plugin_provides_container_formats',
    PluginKind.DAT: 'plugin_provides_dat_formats',
    PluginKind.NAMING: 'plugin_provides_naming_formats',
    PluginKind.DATABASE: 'plugin_provides_databases',
})


class PluginState(Enum):
    '''States that a plugin known to a plugin manager may be in.'''
    UNLOADED = 'unloaded'
    '''Initialized, but `plugin_load()` has not been called.'''
    LOADING = 'loading'
    '''`plugin_load()` is currently running.'''
    LOADED = 'loaded'
    '''`plugin_load()` completed successfully.'''
    UNLOADING = 'unloading'
    '''`plugin_unload()` is currently running.'''
    FAILED = 'failed'
    '''The plugin failed in a way that retrying cannot fix: `plugin_load()` raised an exception, the plugin is part of a dependency cycle,
       it requires a plugin that does not exist, or it could not be initialized when it was reloaded. It is only loaded again if it is
       reloaded.'''
    BLOCKED = 'blocked'
    '''A plugin the plugin requires is not available. The plugin becomes UNLOADED again once all of them are available.'''
    REMOVED = 'removed'
    '''The plugin was unloaded with `PluginManager.unload_plugin()`. It is only loaded again if it is reloaded, or if its module is
       unloaded and loaded again.'''
    SHUT_DOWN = 'shut down'
    '''The plugin manager was shut down after the plugin was loaded, and `plugin_unload()` has been called.'''


class _Keep(Enum):
    '''Type of KEEP.'''
    KEEP = 'keep'


KEEP: Final = _Keep.KEEP
'''Passed as the configuration of a plugin being reloaded to keep the configuration it was last given.'''

type _Ident = tuple[str, str]
type _ConfigValues = Mapping[str, Any] | None
# The message of a warning, and the exception that caused it, if any.
type _Report = tuple[str, Exception | None]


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
class PluginConfigRequirement:
    '''Description and input status of a configuration option needed for some plugin functionality.'''
    description: str
    '''User-facing description of the functionality unavailable when the option is omitted.'''
    specified: bool
    '''Whether the option was passed when the plugin was last initialized, or an initialization was last attempted.

       Any explicitly passed value counts, including None. A dataclass default does not count, and this flag does not
       indicate that the supplied value is valid or that the functionality is available.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class PluginInfo:
    '''Information about a plugin known to a plugin manager.'''
    module: str
    '''Absolute name of the Python module that provides the plugin.'''
    plugin_id: str
    '''ID of the plugin within its module.'''
    name: str
    '''User-friendly name of the plugin.'''
    state: PluginState
    '''Current state of the plugin.'''
    config: object = None
    '''The configuration of the current instance of the plugin, or None if it has none.'''
    requires: tuple[PluginRef, ...] = ()
    '''The plugins the plugin requires.'''
    required_by: tuple[PluginRef, ...] = ()
    '''The plugins with a current instance that require the plugin.'''
    blocked_on: tuple[PluginRef, ...] = ()
    '''The required plugins the plugin is waiting for, which is empty unless the plugin is BLOCKED.'''
    config_requirements: frozendict[str, PluginConfigRequirement] = frozendict()
    '''Configuration requirements and their input status, keyed by option name.'''
    config_replaced: bool = False
    '''Whether the current instance of the plugin has another object as its configuration than the one it was initialized with.'''


def _validate_plugin(modname: str, pid: object, plugin: object) -> None:
    '''Check that an entry in the `FRIT_PLUGINS` mapping of a plugin module is valid, raising PluginException if not.'''
    if not isinstance(pid, str) or _PLUGIN_ID.fullmatch(pid) is None:
        raise PluginException(f'provides a plugin with an invalid ID: {pid!r}')

    if not isinstance(plugin, type) or not issubclass(plugin, FritPlugin):
        raise PluginException(f'provides plugin "{pid}", which is not a FritPlugin subclass.')

    if 'META' not in vars(plugin):
        raise PluginException(f'provides plugin "{pid}", which does not define a name.')

    if isabstract(plugin):
        raise PluginException(f'provides plugin "{pid}", which does not implement all abstract methods.')

    if PluginRef(module=modname, plugin_id=pid) in plugin.META.requires:
        raise PluginException(f'provides plugin "{pid}", which requires itself.')


def _parse_plugin_api_bound(value: object, default_minor: int, attribute: str) -> tuple[int, int]:
    if type(value) is int:
        major, minor = value, default_minor
    elif isinstance(value, tuple) and len(value) == 2:
        major, minor = value
    else:
        raise PluginException(f'has invalid {attribute}: {value!r}')

    if type(major) is not int or type(minor) is not int or major < 1 or not 0 <= minor <= _MAX_PLUGIN_API_MINOR:
        raise PluginException(f'has invalid {attribute}: {value!r}')
    return major, minor


def validate_plugin_module(name: str, ref: object, /) -> ValidatedPluginModule:
    '''Resolve and validate an imported plugin module, or raise PluginException with the reason it is unusable.'''
    if not isinstance(ref, FritPluginModule):
        raise PluginException('is not a FRIT plugin module')

    minimum = _parse_plugin_api_bound(ref.FRIT_PLUGIN_API_MIN_VERSION, 0, 'FRIT_PLUGIN_API_MIN_VERSION')
    maximum = _parse_plugin_api_bound(
        getattr(ref, 'FRIT_PLUGIN_API_MAX_VERSION', minimum[0]), _MAX_PLUGIN_API_MINOR, 'FRIT_PLUGIN_API_MAX_VERSION',
    )
    if minimum > maximum:
        raise PluginException('declares a minimum plugin API version greater than its maximum')

    version = PLUGIN_API_VERSION
    if not minimum <= version <= maximum:
        raise PluginException(
            f'supports plugin API versions {minimum[0]}.{minimum[1]} through {maximum[0]}.{maximum[1]}, '
            f'but version {version[0]}.{version[1]} is provided',
        )

    plugins = ref.FRIT_PLUGINS
    if not isinstance(plugins, Mapping):
        if not callable(plugins):
            raise PluginException('is not a FRIT plugin module')
        try:
            plugins = plugins(*version)
        except Exception as exc:  # noqa: BLE001
            # Plugin factories can raise arbitrary exceptions, just like module imports.
            raise PluginException(f'FRIT_PLUGINS factory failed: {exc}') from exc
        if not isinstance(plugins, Mapping):
            raise PluginException('FRIT_PLUGINS factory did not return a mapping')

    for pid, plugin in plugins.items():
        _validate_plugin(name, pid, plugin)

    return ValidatedPluginModule(
        FRIT_PLUGIN_MODULE_NAME=ref.FRIT_PLUGIN_MODULE_NAME,
        FRIT_PLUGIN_VERSION=ref.FRIT_PLUGIN_VERSION,
        FRIT_PLUGINS=frozendict(plugins),
    )


def _read_plugin_module(name: str) -> ValidatedPluginModule | None:
    ref = _import_complete_module(name)
    if ref is None:
        return None

    try:
        return validate_plugin_module(name, ref)
    except PluginException as exc:
        raise PluginException(f'Plugin module "{name}" {exc}') from exc


def _build_config(plugin: type[FritPlugin[Any]], values: Mapping[str, Any] | None) -> object:
    '''Construct the configuration for a plugin from the given values.

       Raises PluginException if the plugin does not accept configuration
       but some was given, and TypeError or ValueError if the schema
       rejects the configuration values.'''
    schema = plugin.META.config

    if schema is None:
        if values:
            raise PluginException('the plugin does not accept any configuration')

        return None

    return schema(**(values if values is not None else frozendict()))


def _ref(ident: _Ident) -> PluginRef:
    '''Return a PluginRef for a plugin identifier.'''
    return PluginRef(module=ident[0], plugin_id=ident[1])


def _ident(ref: PluginRef) -> _Ident:
    '''Return the plugin identifier for a PluginRef.'''
    return (ref.module, ref.plugin_id)


class PluginReloadError(PluginException):
    '''One or more requested plugins failed to initialize or load during a batch reload.'''
    __slots__ = ('failures',)

    def __init__(self: Self, failures: Mapping[PluginRef, str], /) -> None:
        self.failures = frozendict(failures)
        details = '; '.join(f'{ref}: {reason}' for ref, reason in self.failures.items())
        super().__init__(f'Failed to reload plugins: {details}')

    def __reduce__(self: Self) -> tuple[type[Self], tuple[Mapping[PluginRef, str]], dict[str, object] | None]:
        return type(self), (self.failures,), self.__dict__ or None


class _ConfigError(PluginException):
    '''Raised when the configuration of a plugin cannot be constructed.'''
    __slots__ = ()


class _Result(Enum):
    '''Outcome of resolving a dependency of a plugin being loaded.'''
    LOADED = 'loaded'
    '''The dependency is loaded.'''
    DEFERRED = 'deferred'
    '''The dependency is still loading, because its `plugin_load()` hook led to the dependent being loaded.'''
    BLOCKED = 'blocked'
    '''The dependency is not available.'''
    MISSING = 'missing'
    '''The module of the dependency is loaded, but does not provide it.'''


type _ImportRequest = str | type[FormatPlugin[Any]]
type _ModuleLoad = tuple[Mapping[str, Mapping[str, Any]], Collection[str]]

_PREPARING: Final[ContextVar[frozenset[_ImportRequest]]] = ContextVar('frit.core.plugin.preparing', default=frozenset())


@dataclass(kw_only=True, slots=True)
class _PreparedImports:
    '''Import results for one operation, including failures to report during application.'''
    modules: dict[str, ValidatedPluginModule | Exception | None] = field(default_factory=dict)
    formats: dict[type[FormatPlugin[Any]], _FormatDeclaration | Exception | None] = field(default_factory=dict)

    deferred_modules: dict[str, _ModuleLoad] = field(default_factory=dict)

    @property
    def complete(self: Self) -> bool:
        return all(value is not None for value in (*self.modules.values(), *self.formats.values()))

    def read(self: Self, request: _ImportRequest) -> None:
        preparing = _PREPARING.get()
        token = _PREPARING.set(preparing | {request})
        try:
            if isinstance(request, str):
                try:
                    self.modules[request] = None if request in preparing else _read_plugin_module(request)
                except Exception as error:
                    self.modules[request] = error
            else:
                try:
                    self.formats[request] = None if request in preparing else _read_formats(request)
                except Exception as error:
                    self.formats[request] = error
        finally:
            _PREPARING.reset(token)


def _emit_reports(reports: Iterable[_Report], raised: PluginWarning | None = None, failure: BaseException | None = None) -> None:
    '''Emit a PluginWarning for each of `reports`.

       If warnings are turned into errors, the others are still handled
       before the first one is raised, or `raised` if it is given. If
       `failure` is given, it is an exception that is already propagating.
       It is more important than the warnings, so none of them are raised,
       and those turned into errors are added to it as notes instead.'''
    errors = [] if raised is None else [raised]

    for message, cause in reports:
        try:
            warn_with_cause(message, PluginWarning, cause)
        except PluginWarning as e:
            errors.append(e)

    if failure is not None:
        for error in errors:
            failure.add_note(f'{type(error).__name__}: {error}')
    elif errors:
        raise errors[0]


class PluginManager:
    '''Tracks plugin modules and the plugins they provide.

       All methods are thread-safe. Most code should use the module-level
       functions, which operate on `PLUGIN_MANAGER`, instead of creating
       additional instances.

       Default modules, such as those providing the built-in formats, are
       added with `add_default_module()`, and are loaded without
       configuration the first time plugins are loaded, unless they were
       already loaded explicitly or were disabled with `disable_module()`.
       This lets frontends configure or disable them first.

       When a plugin is loaded, every plugin it requires is loaded first.
       A required plugin whose module is not loaded causes the module to
       be loaded without configuration if it is a default module or is
       advertised by an installed distribution (see
       `discover_plugin_modules()`), and is not disabled. Otherwise, or if
       the required plugin is not available for any other reason, such as
       being excluded, removed, failed, or blocked itself, the plugin is
       marked BLOCKED. A BLOCKED plugin becomes UNLOADED again once all the
       plugins it requires are available, which is checked whenever a
       plugin gets a new instance, a module is loaded or enabled, or the
       advertised modules are refreshed. If it had been loaded before it
       was blocked, it is then loaded immediately; otherwise it is loaded
       when it is next needed. Plugins in a dependency cycle are marked
       FAILED, and plugins requiring a plugin that its module does not
       provide are marked FAILED.

       Unloading or reloading a plugin first unloads every plugin that
       requires it, directly or indirectly, in the reverse of the order they
       were loaded in. Those plugins get new instances with their previous
       configuration, which are BLOCKED until the plugins they require are
       available again.

       Registries passed to `track_registry()` are used to clean up after
       plugins: after a plugin fails to load or is unloaded, every format
       it registered with itself as the owner is unregistered from them.
       The registries in frit track themselves with the manager they load
       plugins from.

       Plugins MUST NOT unload or reload plugins, or refresh the
       advertised modules, from their `plugin_load()` or `plugin_unload()`
       hooks, which raises PluginException.

       Problems with the code of plugins that do not raise an exception are
       reported with a PluginWarning whose `__cause__` is the exception that
       caused it, if any. These warnings are emitted once the operation is
       complete, so turning them into errors does not interrupt it. If it
       fails, they are then added to its exception as notes. Invalid
       configuration, and plugins that are not available in the current
       environment, are logged instead.

       Formats get the configuration of their plugins from the plugin
       manager returned by `active_plugin_manager()`, which is
       `PLUGIN_MANAGER` unless another one was made active with
       `activate()`.'''
    __slots__ = (
        '_advertised',
        '_blocked_on',
        '_closed',
        '_config_objects',
        '_configs',
        '_defaults',
        '_defaults_changed',
        '_defaults_lock',
        '_depth',
        '_disabled',
        '_generation',
        '_hooks',
        '_load_order',
        '_lock',
        '_modules',
        '_pending',
        '_plugins',
        '_prepared',
        '_registries',
        '_registries_lock',
        '_reports',
        '_resume',
        '_states',
        '__weakref__',
    )

    def __init__(self: Self) -> None:
        self._advertised: frozenset[str] | None = None
        self._blocked_on: dict[_Ident, tuple[PluginRef, ...]] = dict()
        self._closed = False
        self._config_objects: dict[_Ident, object] = dict()
        self._configs: dict[_Ident, _ConfigValues] = dict()
        self._defaults: list[str] = list()
        self._defaults_changed = False
        self._defaults_lock = Lock()
        self._depth = 0
        self._disabled: set[str] = set()
        self._generation = 0
        self._hooks = 0
        self._load_order: list[_Ident] = list()
        self._lock = RLock()
        self._modules: dict[str, ValidatedPluginModule] = dict()
        self._pending: list[_Ident] = list()
        self._plugins: dict[_Ident, FritPlugin] = dict()
        self._prepared = _PreparedImports()
        self._registries: dict[int, weakref[TrackedRegistry]] = dict()
        self._registries_lock = Lock()
        # The messages and causes of the warnings to emit once the current operation is complete.
        self._reports: list[_Report] = list()
        self._resume: set[_Ident] = set()
        self._states: dict[_Ident, PluginState] = dict()

    @property
    def generation(self: Self) -> int:
        '''A counter that increases whenever the state or the configuration of a plugin module or plugin changes.

           This includes modules being loaded, unloaded, disabled, enabled,
           or added as default modules, and the manager being shut down.
           Reading information from the manager does not change it.'''
        with self._locked():
            return self._generation

    def _set_state(self: Self, ident: _Ident, state: PluginState) -> None:
        '''Set the state of a plugin. The caller MUST hold the lock.'''
        self._states[ident] = state
        self._generation += 1

    def _set_disabled(self: Self, modname: str, disabled: bool) -> None:
        '''Set whether a plugin module is disabled. The caller MUST hold the lock.'''
        if disabled is (modname in self._disabled):
            return

        if disabled:
            self._disabled.add(modname)
        else:
            self._disabled.remove(modname)

        self._generation += 1

    @contextmanager
    def _locked(self: Self) -> Iterator[None]:
        '''Hold the lock, processing default modules added while it was held once it is released, as described for _settle().'''
        failure: BaseException | None = None
        raised: PluginWarning | None = None

        try:
            with self._lock:
                yield
        except BaseException as e:
            failure = e
            raise
        finally:
            try:
                self._settle()
            except PluginWarning as e:
                raised = e

            _emit_reports((), raised, failure)

    @contextmanager
    def _operation(
        self: Self, *, module: str | None = None, exclude: Collection[str] = (), defaults: bool = False,
        kinds: tuple[PluginKind, ...] = (), reload_module: bool = False, reload: Collection[_Ident] = (),
        retry_pending: bool = True,
    ) -> Iterator[None]:
        '''Stage imports between locked planning passes, then apply under the lock.

           Each pass plans against current state, since a concurrent operation or
           a module initializer may have changed it while the lock was released.
           Reentrant calls from lifecycle hooks can use the prepared imports.
           '''
        imports = _PreparedImports()
        pending = False
        reports: list[_Report] = []
        raised: PluginWarning | None = None
        failure: BaseException | None = None
        try:
            while True:
                with self._lock:
                    outermost = self._depth == 0
                    needed = self._imports_needed(
                        imports, module=module, exclude=exclude, defaults=defaults, kinds=kinds,
                        reload_module=reload_module, reload=reload,
                    ) if outermost else ()
                    if not needed:
                        if outermost:
                            self._prepared = imports
                        self._depth += 1
                        try:
                            yield
                            if outermost:
                                self._drain()
                                pending = bool(self._pending) and imports.complete
                        finally:
                            self._depth -= 1
                            if outermost:
                                self._prepared = _PreparedImports()
                                reports.extend(self._reports)
                                self._reports.clear()
                        break

                for request in needed:
                    imports.read(request)

            for name, (config, excluded) in imports.deferred_modules.items():
                try:
                    self.load_plugin_module(name, config, excluded)
                except PluginWarning as e:
                    # The module was loaded, but warnings are turned into errors.
                    raised = raised or e
                except Exception as e:
                    reports.append((f'Exception encountered while loading deferred plugin module {name}: {e!r}', e))

            if pending and retry_pending:
                with self._operation(retry_pending=False):
                    pass
        except BaseException as e:
            failure = e
            raise
        finally:
            try:
                self._settle()
            except PluginWarning as e:
                raised = raised or e
            except BaseException as e:
                failure = e
                raise
            finally:
                _emit_reports(reports, raised, failure)

    def _report(self: Self, message: str, cause: Exception | None = None) -> None:
        '''Emit a PluginWarning once the current operation is complete. The caller MUST hold the lock.

           It is not emitted immediately, as this raises an exception if
           warnings are turned into errors, which would leave the plugins in
           an inconsistent state.'''
        self._reports.append((message, cause))

    def _report_instantiation(self: Self, ident: _Ident, error: Exception) -> None:
        '''Report that a new instance of a plugin could not be created, as described for the class. The caller MUST hold the lock.'''
        message = f'Failed to initialize plugin {ident[1]} from {ident[0]}'

        if isinstance(error, (_ConfigError, PluginUnavailable)):
            _LOGGER.error(f'{message}: {error}')
        else:
            self._report(f'{message}: {error!r}', error)

    def _imports_needed(
        self: Self, imports: _PreparedImports, *, module: str | None, exclude: Collection[str], defaults: bool,
        kinds: tuple[PluginKind, ...], reload_module: bool, reload: Collection[_Ident],
    ) -> tuple[_ImportRequest, ...]:
        '''Plan imports against current state. The caller holds the lock.'''
        if self._closed:
            return ()
        needed: dict[_ImportRequest, None] = {}
        candidates: dict[_Ident, type[FritPlugin[Any]]] = {}
        default_names = self.default_modules
        advertised = None

        def declaration(name: str) -> ValidatedPluginModule | None:
            if name in self._disabled:
                return None
            if name in self._modules:
                return self._modules[name]
            if name not in imports.modules:
                needed[name] = None
                return None
            ref = imports.modules[name]
            return None if isinstance(ref, Exception) else ref

        def may_provide(cls: type[FritPlugin[Any]]) -> bool:
            base = FormatPlugin if issubclass(cls, FormatPlugin) else FritPlugin
            return (issubclass(cls, FormatPlugin) and cls.KIND in kinds) or any(
                getattr(cls, _PROVIDES_PROPERTIES[kind]) is not getattr(base, _PROVIDES_PROPERTIES[kind]) for kind in kinds
            )

        reload_targets = set(reload)
        if module is not None:
            ref = declaration(module)
            if reload_module and ref is not None:
                candidates.update(((module, pid), cls) for pid, cls in ref.FRIT_PLUGINS.items() if pid not in exclude)
                reload_targets.update(ident for ident in self._states if ident[0] == module)

        if defaults:
            for name in default_names:
                ref = declaration(name)
                if kinds and ref is not None and name not in self._modules:
                    candidates.update(((name, pid), cls) for pid, cls in ref.FRIT_PLUGINS.items() if may_provide(cls))

        for ident, plugin in self._plugins.items():
            if ident in self._resume or ident in self._pending or (
                kinds and self._states[ident] is PluginState.UNLOADED
                and may_provide(type(plugin))
            ):
                candidates[ident] = type(plugin)
        for ident in reload:
            if ident[0] in self._modules and (cls := self._modules[ident[0]].FRIT_PLUGINS.get(ident[1])) is not None:
                candidates[ident] = cls
        if reload_targets:
            for ident in self._dependents(reload_targets):
                if self._states[ident] is PluginState.LOADED:
                    candidates[ident] = type(self._plugins[ident])

        visited: set[_Ident] = set()
        remaining = list(candidates.items())
        while remaining:
            ident, cls = remaining.pop()
            if ident in visited:
                continue
            visited.add(ident)
            if issubclass(cls, FormatPlugin) and cls not in imports.formats:
                needed[cls] = None
            for dep in cls.META.requires:
                dependency = _ident(dep)
                if dependency in visited:
                    continue
                state = self._states.get(dependency)
                if dependency not in candidates and state in (PluginState.LOADED, PluginState.LOADING, PluginState.REMOVED, PluginState.FAILED):
                    continue
                if dep.module not in self._modules and dep.module not in default_names:
                    if advertised is None:
                        advertised = self._advertised_modules()
                    if dep.module not in advertised:
                        continue
                ref = declaration(dep.module)
                if ref is not None and (required := ref.FRIT_PLUGINS.get(dep.plugin_id)) is not None:
                    remaining.append((dependency, required))
        return tuple(needed)

    def _drain(self: Self) -> None:
        '''Retry blocked plugins if default modules were added, and load the queued plugins. The caller MUST hold the lock.'''
        deferred = []
        while True:
            with self._defaults_lock:
                changed = self._defaults_changed
                self._defaults_changed = False

            if changed:
                self._generation += 1
                self._retry_blocked()

            if self._pending:
                ident = self._pending.pop(0)

                if self._states.get(ident) is PluginState.UNLOADED:
                    self._load(ident, (), immediate=True)
                    if self._states.get(ident) is PluginState.UNLOADED:
                        deferred.append(ident)
            elif not changed:
                break

        self._pending.extend(deferred)

    def _settle(self: Self) -> None:
        '''Process default modules added while another thread held the lock.'''
        while True:
            with self._defaults_lock:
                if not self._defaults_changed:
                    return

            if not self._lock.acquire(blocking=False):
                return

            try:
                if self._depth:
                    return
                with self._defaults_lock:
                    self._defaults_changed = False
                self._generation += 1
                self._retry_blocked()
                pending = bool(self._pending)
            finally:
                self._lock.release()

            if pending:
                with self._operation():
                    pass

    def _check_not_in_hook(self: Self) -> None:
        '''Raise PluginException if a plugin hook is running.'''
        if self._hooks:
            raise PluginException('Plugins cannot be unloaded or reloaded from plugin_load() or plugin_unload().')

    def _check_plugin(self: Self, ident: _Ident) -> type[FritPlugin[Any]]:
        '''Return the class of a plugin of a loaded module, raising PluginException if there is no such plugin.'''
        modname, pid = ident

        if modname not in self._modules:
            raise PluginException(f'Plugin module "{modname}" is not loaded.')

        plugins = self._modules[modname].FRIT_PLUGINS

        if pid not in plugins:
            raise PluginException(f'Plugin module "{modname}" does not provide a plugin with ID "{pid}".')

        return plugins[pid]

    def track_registry(self: Self, registry: TrackedRegistry) -> None:
        '''Clean up after plugins in `registry`, as described for the class.

           Registries are tracked through weak references, so tracking a
           registry does not keep it alive.'''
        with self._registries_lock:
            # Registries are mappings, which are not hashable, so they are keyed by identity.
            self._registries[id(registry)] = weakref(registry)

    def untrack_registry(self: Self, registry: TrackedRegistry) -> None:
        '''Stop tracking a registry passed to `track_registry()`. Untracking a registry that is not tracked does nothing.'''
        with self._registries_lock:
            self._registries.pop(id(registry), None)

    def _cleanup(self: Self, plugin: FritPlugin) -> None:
        '''Unregister every format registered by a plugin from the tracked registries.'''
        with self._registries_lock:
            registries: list[TrackedRegistry] = []

            for key, ref in tuple(self._registries.items()):
                registry = ref()

                if registry is None:
                    del self._registries[key]
                else:
                    registries.append(registry)

        for registry in registries:
            try:
                registry.unregister_owner(plugin)
            except Exception as e:
                self._report(f'Exception encountered while unregistering the formats of plugin {plugin.META.name}: {e!r}', e)

    def _instantiate(self: Self, ident: _Ident, values: _ConfigValues) -> None:
        '''Create a new instance of a plugin, which becomes UNLOADED.

           The configuration values are recorded even if creating the
           instance fails. Errors from building the configuration raise
           _ConfigError, and errors from initializing the plugin are passed
           on, with nothing changed other than the recorded configuration.'''
        plugin = self._check_plugin(ident)
        values = None if values is None else frozendict(values)
        self._configs[ident] = values
        self._generation += 1

        try:
            config = _build_config(plugin, values)
        except (PluginException, TypeError, ValueError) as e:
            raise _ConfigError(str(e)) from e

        pref = plugin(config)
        self._plugins[ident] = pref
        self._config_objects[ident] = config
        self._set_state(ident, PluginState.UNLOADED)
        self._blocked_on.pop(ident, None)

    def _available(self: Self, ref: PluginRef) -> bool:
        '''Return whether a required plugin can be loaded without being reloaded.'''
        modname = ref.module

        if modname not in self._modules:
            return modname not in self._disabled and (modname in self.default_modules or modname in self._advertised_modules())

        return self._states.get(_ident(ref)) in (PluginState.UNLOADED, PluginState.LOADING, PluginState.LOADED)

    def _retry_blocked(self: Self) -> None:
        '''Make BLOCKED plugins whose required plugins are all available UNLOADED again, queueing those to be loaded immediately.'''
        changed = True

        # Unblocking a plugin may make plugins requiring it available, so this is repeated until nothing changes.
        while changed:
            changed = False

            for ident, state in tuple(self._states.items()):
                if state is not PluginState.BLOCKED or not all(self._available(ref) for ref in self._plugins[ident].META.requires):
                    continue

                _LOGGER.debug(f'Plugin {ident[1]} from {ident[0]} is no longer blocked')
                self._set_state(ident, PluginState.UNLOADED)
                del self._blocked_on[ident]
                changed = True

                if ident in self._resume:
                    self._resume.discard(ident)
                    self._pending.append(ident)

    def _advertised_modules(self: Self) -> frozenset[str]:
        '''Return the modules advertised by installed distributions, discovering them the first time.'''
        if self._advertised is None:
            self._advertised = frozenset(discover_plugin_modules())

        return self._advertised

    def refresh_advertised_modules(self: Self) -> None:
        '''Discover the plugin modules advertised by installed distributions again.

           Plugins whose required plugins become available as a result are
           unblocked, as described for the class.'''
        with self._operation():
            self._check_not_in_hook()
            self._advertised = None
            self._retry_blocked()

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
           `disable_module()`.

           Plugins waiting for plugins from the module are unblocked once
           it is loaded, as described for the class.'''
        with self._operation(module=modname):
            self._check_open()
            if self._depth > 1 and modname not in self._modules and modname not in self._disabled and modname not in self._prepared.modules:
                self._prepared.deferred_modules.setdefault(modname, (frozendict(config), tuple(exclude)))
            else:
                self._load_module(modname, config, exclude)

    def _load_module(
        self: Self, modname: str, config: Mapping[str, Mapping[str, Any]] = frozendict(), exclude: Collection[str] = (),
        *, imported: ValidatedPluginModule | None = None,
    ) -> None:
        '''Publish an imported plugin module while holding the manager lock.'''
        if modname in self._modules:
            return
        if modname in self._disabled:
            raise PluginException(f'Plugin module "{modname}" is disabled.')

        ref = self._prepared.modules.get(modname) if imported is None else imported
        if ref is None:
            return
        _LOGGER.info(f'Loading plugin module: {modname}')
        if isinstance(ref, Exception):
            raise ref

        _LOGGER.info(f'Plugin module: {ref.FRIT_PLUGIN_MODULE_NAME} ({ref.FRIT_PLUGIN_VERSION})')

        for pid in (set(config) | set(exclude)) - set(ref.FRIT_PLUGINS):
            self._report(f'Plugin module "{modname}" does not provide a plugin with ID "{pid}".')

        self._modules[modname] = ref
        self._generation += 1

        for pid, plugin in ref.FRIT_PLUGINS.items():
            if pid in exclude:
                _LOGGER.info(f'Skipping {plugin.META.name} ({pid}) from {ref.FRIT_PLUGIN_MODULE_NAME}')
                continue

            _LOGGER.debug(f'Initializing {plugin.META.name} ({pid}) from {ref.FRIT_PLUGIN_MODULE_NAME}')

            try:
                self._instantiate((modname, pid), config.get(pid))
            except _ConfigError as e:
                _LOGGER.error(f'Invalid configuration for plugin {pid} from {modname}: {e}')
            except PluginUnavailable as e:
                _LOGGER.info(f'Plugin {pid} from {modname} is unavailable: {e}')
            except Exception as e:
                self._report_instantiation((modname, pid), e)

        self._retry_blocked()
        _LOGGER.debug(f'Finished loading plugin module: {ref.FRIT_PLUGIN_MODULE_NAME}')

    @property
    def default_modules(self: Self) -> tuple[str, ...]:
        '''The default plugin modules, in the order they were added.'''
        with self._defaults_lock:
            return tuple(self._defaults)

    def add_default_module(self: Self, modname: str) -> None:
        '''Add a plugin module to load without configuration when plugins are first loaded.

           Adding a module that was already added does nothing. See the
           class docstring for when default modules are loaded.'''
        with self._defaults_lock:
            if modname in self._defaults:
                return

            self._defaults.append(modname)
            self._defaults_changed = True

        self._settle()

    def disable_module(self: Self, modname: str) -> None:
        '''Prevent a plugin module from being loaded, including as a default module or to provide a required plugin.

           PluginException is raised if the module is already loaded.'''
        with self._locked():
            if modname in self._modules:
                raise PluginException(f'Plugin module "{modname}" is already loaded.')

            self._set_disabled(modname, True)

    def enable_module(self: Self, modname: str) -> None:
        '''Undo `disable_module()`. Enabling a module that is not disabled does nothing.

           Plugins whose required plugins become available as a result are
           unblocked, as described for the class.'''
        with self._operation():
            self._set_disabled(modname, False)
            self._retry_blocked()

    def load_default_modules(self: Self) -> None:
        '''Load the default modules that are neither loaded nor disabled, in the order they were added.

           This is called by `load_plugins()`. A default module that
           cannot be loaded is reported with a PluginWarning and disabled,
           so that it is not tried again.'''
        with self._operation(defaults=True):
            self._check_open()

            for modname in self.default_modules:
                if modname in self._modules or modname in self._disabled:
                    continue

                try:
                    self._load_module(modname)
                except Exception as e:
                    self._report(f'Exception encountered while loading default plugin module {modname}: {e!r}', e)
                    self._set_disabled(modname, True)

    def _resolve(self: Self, dep: _Ident, stack: tuple[_Ident, ...]) -> _Result:
        '''Load a plugin required by the plugin on top of `stack`, which lists the plugins being loaded, outermost first.'''
        modname, pid = dep

        if modname not in self._modules:
            if modname in self._disabled or not (modname in self.default_modules or modname in self._advertised_modules()):
                return _Result.BLOCKED

            try:
                self._load_module(modname)
            except Exception as e:
                self._report(f'Failed to load plugin module {modname}, which provides a plugin required by {stack[-1][1]}: {e}', e)
                return _Result.BLOCKED

        if modname not in self._modules:
            return _Result.DEFERRED

        if pid not in self._modules[modname].FRIT_PLUGINS:
            return _Result.MISSING

        if dep in stack:
            cycle = stack[stack.index(dep):]
            self._report(f'Plugin dependency cycle: {" -> ".join(str(_ref(x)) for x in (*cycle, dep))}')

            for ident in cycle:
                self._set_state(ident, PluginState.FAILED)

            return _Result.BLOCKED

        if self._states.get(dep) is PluginState.UNLOADED:
            self._load(dep, stack, immediate=False)

        match self._states.get(dep):
            case PluginState.LOADED:
                return _Result.LOADED
            case PluginState.LOADING | PluginState.UNLOADED:
                return _Result.DEFERRED
            case _:
                return _Result.BLOCKED

    def _load(self: Self, ident: _Ident, stack: tuple[_Ident, ...], *, immediate: bool) -> None:
        '''Load an UNLOADED plugin, loading the plugins it requires first.

           `stack` lists the plugins whose dependencies are being loaded,
           outermost first. If `immediate` is True and the plugin ends up
           BLOCKED, it is loaded as soon as it is unblocked.'''
        modname, pid = ident
        plugin = self._plugins[ident]
        if isinstance(plugin, FormatPlugin) and self._prepared.formats.get(type(plugin)) is None:
            return
        stack = (*stack, ident)
        results = {ref: self._resolve(_ident(ref), stack) for ref in plugin.META.requires}

        if self._states[ident] is not PluginState.UNLOADED:
            # The plugin is part of a dependency cycle, or was loaded while resolving its dependencies.
            return

        if missing := [str(ref) for ref, result in results.items() if result is _Result.MISSING]:
            self._report(f'Plugin {pid} from {modname} requires plugins that do not exist: {", ".join(missing)}')
            self._set_state(ident, PluginState.FAILED)
            return

        if blocked := tuple(ref for ref, result in results.items() if result is _Result.BLOCKED):
            _LOGGER.info(f'Plugin {pid} from {modname} is blocked on {", ".join(map(str, blocked))}')
            self._set_state(ident, PluginState.BLOCKED)
            self._blocked_on[ident] = blocked

            if immediate:
                self._resume.add(ident)

            return

        if _Result.DEFERRED in results.values():
            return

        _LOGGER.info(f'Loading plugin {pid} from {modname}')
        # Mark the plugin first, so that a call made while plugin_load() runs, such as by a registry the plugin registers formats with,
        # does not load it again.
        self._set_state(ident, PluginState.LOADING)
        self._hooks += 1

        token = _FORMAT_IMPORTS.set(self._prepared.formats)
        try:
            plugin.plugin_load()
        except PluginUnavailable as e:
            _LOGGER.info(f'Plugin {pid} from {modname} is unavailable: {e}')
            self._set_state(ident, PluginState.FAILED)
            self._cleanup(plugin)
        except Exception as e:
            self._report(f'Exception encountered while loading plugin {pid} from {modname}: {e!r}', e)
            self._set_state(ident, PluginState.FAILED)
            self._cleanup(plugin)
        else:
            self._set_state(ident, PluginState.LOADED)
            self._load_order.append(ident)
        finally:
            _FORMAT_IMPORTS.reset(token)
            self._hooks -= 1

    def load_plugins(self: Self, *kinds: PluginKind) -> None:
        '''Load every unloaded plugin that provides any of the given kinds of functionality, and the plugins they require.

           A plugin is loaded completely, including functionality of
           kinds that were not asked for. Whether a plugin provides a
           given kind is checked each time this is called, so a plugin
           that did not provide a kind earlier may be loaded by a later
           call.

           This may be called again from within a `plugin_load()` hook,
           in which case the plugin being loaded is skipped, and plugins
           requiring it are loaded by a later call. Default modules are
           loaded first, with `load_default_modules()`.'''
        with self._operation(defaults=True, kinds=kinds):
            self._check_open()
            self.load_default_modules()

            for ident in tuple(self._states):
                # Plugins loaded earlier in the loop may have loaded this one, or made it BLOCKED.
                if self._states[ident] is not PluginState.UNLOADED:
                    continue

                modname, pid = ident

                try:
                    provides = any(getattr(self._plugins[ident], _PROVIDES_PROPERTIES[kind]) for kind in kinds)
                except Exception as e:
                    self._report(f'Exception encountered while loading plugin {pid} from {modname}: {e!r}', e)
                    self._set_state(ident, PluginState.FAILED)
                    continue

                if provides:
                    self._load(ident, (), immediate=False)

    def _unload_instance(self: Self, ident: _Ident, state: PluginState) -> None:
        '''Unload the current instance of a LOADED plugin, leaving it in `state`.'''
        modname, pid = ident
        plugin = self._plugins[ident]
        _LOGGER.debug(f'Unloading plugin {pid} from {modname}')
        self._set_state(ident, PluginState.UNLOADING)
        self._hooks += 1

        try:
            plugin.plugin_unload()
        except Exception as e:
            self._report(f'Exception encountered while unloading plugin {pid} from {modname}: {e!r}', e)
        finally:
            self._hooks -= 1

        self._cleanup(plugin)
        self._load_order.remove(ident)
        self._set_state(ident, state)

    def _dependents(self: Self, targets: Collection[_Ident]) -> set[_Ident]:
        '''Return the plugins with a current instance that require any of `targets`, directly or indirectly, excluding `targets`.'''
        found = set(targets)
        changed = True

        while changed:
            changed = False

            for ident, plugin in self._plugins.items():
                if ident not in found and any(_ident(ref) in found for ref in plugin.META.requires):
                    found.add(ident)
                    changed = True

        return found - set(targets)

    def _unload(self: Self, targets: Collection[_Ident]) -> None:
        '''Unload `targets` and the plugins requiring them, as described for the class, leaving `targets` REMOVED.'''
        dependents = self._dependents(targets)
        closure = dependents | set(targets)
        previous = {ident: self._states[ident] for ident in closure if ident in self._plugins}

        for ident in reversed(tuple(self._load_order)):
            if ident in closure:
                self._unload_instance(ident, PluginState.UNLOADED)

        for ident in [x for x in self._states if x in targets]:
            self._plugins.pop(ident, None)
            self._config_objects.pop(ident, None)
            self._set_state(ident, PluginState.REMOVED)
            self._blocked_on.pop(ident, None)
            self._resume.discard(ident)

        for ident in [x for x in self._states if x in dependents]:
            if previous[ident] is PluginState.FAILED:
                continue

            if previous[ident] is PluginState.LOADED:
                try:
                    self._instantiate(ident, self._configs.get(ident))
                except Exception as e:
                    self._report_instantiation(ident, e)
                    self._plugins.pop(ident, None)
                    self._config_objects.pop(ident, None)
                    self._set_state(ident, PluginState.FAILED)
                    continue

                self._resume.add(ident)

            self._set_state(ident, PluginState.BLOCKED)

        # Recorded once every plugin affected has its new state.
        for ident in dependents:
            if self._states.get(ident) is PluginState.BLOCKED:
                self._blocked_on[ident] = tuple(ref for ref in self._plugins[ident].META.requires if not self._available(ref))

    def unload_plugin(self: Self, modname: str, plugin_id: str) -> None:
        '''Unload a plugin and discard its instance, leaving it REMOVED.

           Plugins requiring it are unloaded first, as described for the
           class. A plugin that was never loaded is just discarded.
           PluginException is raised if the module is not loaded or does not
           provide the plugin.'''
        with self._operation():
            self._check_open()
            self._check_not_in_hook()
            ident = (modname, plugin_id)
            self._check_plugin(ident)
            _LOGGER.info(f'Unloading plugin {plugin_id} from {modname}')
            self._unload((ident,))

    def reload_plugins(self: Self, changes: Mapping[tuple[str, str], _ConfigValues | _Keep]) -> None:
        '''Reload several plugins as one operation, giving them new configuration.

           `changes` maps (module name, plugin ID) pairs to the keyword
           arguments used to configure the new instance of each plugin, or
           to None for no configuration, or to KEEP to reuse the
           configuration it was last given. Any plugin provided by a loaded
           module may be reloaded, whatever its state, including plugins
           that were excluded or failed.

           The plugins, and the plugins requiring them, are unloaded once,
           as described for the class. The plugins then get new instances,
           and are loaded immediately, along with the plugins they require.
           Plugins requiring them that were loaded before are loaded again
           immediately, with their previous configuration; those that were
           not loaded are left to be loaded when needed.

           If any of the plugins cannot be initialized or loaded, it ends up
           FAILED or BLOCKED, and once all the others have been handled,
           PluginReloadError is raised listing every such failure. Failures of
           plugins requiring them are only reported as described for the
           class. PluginException is also
           raised, before anything is changed, if a module is not loaded or
           does not provide the plugin.'''
        errors: dict[PluginRef, str] = {}

        try:
            with self._operation(reload=changes):
                self._check_open()
                self._check_not_in_hook()

                for ident in changes:
                    self._check_plugin(ident)

                if not self._prepared.complete:
                    raise PluginException('Cannot reload plugins while their declarations are being imported.')

                _LOGGER.info(f'Reloading plugins: {", ".join(str(_ref(x)) for x in changes)}')
                self._unload(tuple(changes))
                loaded: list[_Ident] = []

                for ident, values in changes.items():
                    try:
                        self._instantiate(ident, self._configs.get(ident) if values is KEEP else values)
                    except Exception as e:
                        self._report_instantiation(ident, e)
                        errors[_ref(ident)] = str(e)
                        self._set_state(ident, PluginState.FAILED)
                    else:
                        loaded.append(ident)

                self._retry_blocked()

                for ident in loaded:
                    if self._states[ident] is PluginState.UNLOADED:
                        self._load(ident, (), immediate=True)

                    if self._states[ident] is not PluginState.LOADED:
                        errors[_ref(ident)] = self._states[ident].value
        except PluginWarning:
            # Warnings are turned into errors, which is only raised once the operation has completed.
            if not errors:
                raise

            raise PluginReloadError(errors)

        # Raised once the operation has completed, so that the plugins requiring the reloaded plugins are still loaded again.
        if errors:
            raise PluginReloadError(errors)

    def reload_plugin(self: Self, modname: str, plugin_id: str, config: _ConfigValues | _Keep = KEEP) -> None:
        '''Reload one plugin, as `reload_plugins({(modname, plugin_id): config})` does.'''
        self.reload_plugins({(modname, plugin_id): config})

    def unload_plugin_module(self: Self, modname: str, *, disable: bool = False) -> None:
        '''Unload every plugin from a plugin module, and forget the module.

           Plugins from other modules requiring them are unloaded first, as
           described for the class. The Python module itself stays
           imported, and `load_plugin_module()` can load it again later. If
           `disable` is True, the module is also disabled with
           `disable_module()`, in which case the module MAY already be
           unloaded. Otherwise PluginException is raised if it is not
           loaded.'''
        with self._operation():
            self._check_open()
            self._check_not_in_hook()

            if modname not in self._modules:
                if not disable:
                    raise PluginException(f'Plugin module "{modname}" is not loaded.')
            else:
                _LOGGER.info(f'Unloading plugin module: {modname}')
                targets = tuple(ident for ident in self._states if ident[0] == modname)
                self._unload(targets)

                for ident in targets:
                    del self._states[ident]
                    self._configs.pop(ident, None)

                del self._modules[modname]
                self._generation += 1

            if disable:
                self._set_disabled(modname, True)

    def reload_plugin_module(
        self: Self,
        modname: str,
        config: Mapping[str, Mapping[str, Any]] = frozendict(),
        exclude: Collection[str] = (),
    ) -> None:
        '''Unload a plugin module, and load it again with new arguments as one operation.

           This is `unload_plugin_module()` followed by
           `load_plugin_module()`, except that every plugin of the module
           that is initialized, and every plugin requiring them that was
           loaded before, is loaded immediately. A module that is not
           loaded is just loaded.'''
        with self._operation(module=modname, exclude=exclude, reload_module=True):
            self._check_open()
            self._check_not_in_hook()

            if not self._prepared.complete:
                raise PluginException('Cannot reload a plugin module while its declarations are being imported.')

            imported = self._modules.get(modname)
            if imported is not None:
                self.unload_plugin_module(modname)

            self._load_module(modname, config, exclude, imported=imported)

            for ident, state in tuple(self._states.items()):
                if ident[0] == modname and state is PluginState.UNLOADED:
                    self._load(ident, (), immediate=True)

    def shutdown(self: Self) -> None:
        '''Unload every loaded plugin, in the reverse of the order they were loaded in.

           This is called automatically for `PLUGIN_MANAGER` when the
           interpreter exits. Once it has been called, no further plugin
           modules or plugins can be loaded with this manager, and calling
           it again does nothing. Problems with the code of plugins are
           logged instead of causing a warning, as the code that handles
           warnings may not be active any more when the interpreter exits.'''
        with self._locked():
            if self._closed:
                return

            self._closed = True
            self._generation += 1

            for ident in reversed(tuple(self._load_order)):
                self._unload_instance(ident, PluginState.SHUT_DOWN)

            reports = tuple(self._reports)
            self._reports.clear()

        for message, cause in reports:
            _LOGGER.error(message, exc_info=cause)

    def loaded_plugin(self: Self, modname: str, plugin_id: str) -> FritPlugin[Any] | None:
        '''Return the instance of a plugin if it is LOADED, or None otherwise.

           Plugins are not loaded by this, so None is also returned for a
           plugin that is not loaded yet because nothing has needed it.'''
        with self._locked():
            ident = (modname, plugin_id)
            return self._plugins.get(ident) if self._states.get(ident) is PluginState.LOADED else None

    def format_provider(self: Self, fmt: object, /) -> FormatPlugin[Any] | None:
        '''Return the LOADED plugin that provides a format, or None if there is none.

           Only plugins that are subclasses of FormatPlugin are
           considered. Plugins are not loaded by this.'''
        with self._locked():
            loaded = tuple(
                plugin for ident, plugin in self._plugins.items()
                if self._states.get(ident) is PluginState.LOADED and isinstance(plugin, FormatPlugin)
            )

        for plugin in loaded:
            if any(provided is fmt for provided in _read_format_classes(type(plugin)) or ()):
                return plugin

        return None

    @contextmanager
    def activate(self: Self) -> Iterator[Self]:
        '''Make this manager the one `active_plugin_manager()` returns in the current context until the block exits.

           The active manager is stored in a context variable, so it applies to the calling thread or
           asyncio task only. Threads started from the block do not inherit it unless they run in a copy
           of the context, from `contextvars.copy_context()`, and other processes never do.'''
        token = _ACTIVE_MANAGER.set(self)

        try:
            yield self
        finally:
            _ACTIVE_MANAGER.reset(token)

    @property
    def closed(self: Self) -> bool:
        '''Whether `shutdown()` has been called.'''
        with self._locked():
            return self._closed

    def _check_open(self: Self) -> None:
        '''Raise PluginException if the manager has been shut down.'''
        if self._closed:
            raise PluginException('The plugin manager has been shut down.')

    def modules(self: Self) -> tuple[PluginModuleInfo, ...]:
        '''Return information about every loaded plugin module, in the order they were loaded.'''
        with self._locked():
            return tuple(
                PluginModuleInfo(module=modname, name=ref.FRIT_PLUGIN_MODULE_NAME, version=ref.FRIT_PLUGIN_VERSION)
                for modname, ref in self._modules.items()
            )

    def plugins(self: Self) -> tuple[PluginInfo, ...]:
        '''Return information about every plugin of a loaded module that has been initialized, in the order they were first initialized.

           The `PluginInfo.config_requirements` mapping reports the options declared by each plugin and which were explicitly
           supplied. Querying this information does not load any plugins.'''
        with self._locked():
            ret = []

            for ident, state in self._states.items():
                cls = self._modules[ident[0]].FRIT_PLUGINS[ident[1]]
                instance = self._plugins.get(ident)
                values = self._configs.get(ident)
                ret.append(PluginInfo(
                    module=ident[0],
                    plugin_id=ident[1],
                    name=cls.META.name,
                    state=state,
                    config=None if instance is None else instance.config,
                    requires=cls.META.requires,
                    required_by=tuple(
                        _ref(other) for other, plugin in self._plugins.items()
                        if any(_ident(ref) == ident for ref in plugin.META.requires)
                    ),
                    blocked_on=self._blocked_on.get(ident, ()),
                    config_requirements=frozendict({
                        option: PluginConfigRequirement(description=description, specified=values is not None and option in values)
                        for option, description in cls.META.config_requirements.items()
                    }),
                    config_replaced=instance is not None and instance.config is not self._config_objects[ident],
                ))

            return tuple(ret)


def discover_plugin_modules() -> tuple[str, ...]:
    '''Return the names of the plugin modules advertised by installed distributions, sorted and without duplicates.

       Distributions advertise plugin modules with entry points in the
       `PLUGIN_ENTRY_POINT_GROUP` group, whose values MUST be absolute
       module names without an object reference, for example:

       `[project.entry-points."frit.plugins"]`
       `my-plugins = "my_package.frit_plugins"`

       The entry point names are ignored. Entry points that refer to an
       object within a module are warned about and skipped. The modules are not
       imported; pass the names to `load_plugin_module()` to load them.'''
    modules = set()

    for ep in entry_points(group=PLUGIN_ENTRY_POINT_GROUP):
        if ':' in ep.value:
            warn_with_cause(f'Ignoring plugin entry point "{ep.name}" ({ep.value}): it must refer to a module, not an object.', PluginWarning)
            continue

        modules.add(ep.module)

    return tuple(sorted(modules))


#: The plugin modules providing the built-in plugins of frit.core, in the order they are loaded.
BUILTIN_MODULES: Final = (
    'frit.core.file.container',
    'frit.core.file.patch',
    'frit.core.formats',
    'frit.core.file.naming',
    'frit.core.dat.formats',
    'frit.core.dat.databases',
)

PLUGIN_MANAGER: Final = PluginManager()
'''The plugin manager used by the module-level functions. It is shut down automatically when the interpreter exits.

   The plugin modules in `BUILTIN_MODULES` are added to it as default modules.'''

for _modname in BUILTIN_MODULES:
    PLUGIN_MANAGER.add_default_module(_modname)

atexit.register(PLUGIN_MANAGER.shutdown)

_ACTIVE_MANAGER: Final[ContextVar[PluginManager | None]] = ContextVar('frit.core.plugin.active_manager', default=None)


def active_plugin_manager() -> PluginManager:
    '''Return the plugin manager whose plugins configure formats in the current context.

       This is the manager made active with `PluginManager.activate()`, or `PLUGIN_MANAGER` if there is none.'''
    manager = _ACTIVE_MANAGER.get()
    return PLUGIN_MANAGER if manager is None else manager


def active_plugin_config(modname: str, plugin_id: str) -> object:
    '''Return the configuration of a plugin if it is loaded by the active plugin manager, or None otherwise.

       See `active_plugin_manager()` and `PluginManager.loaded_plugin()`.'''
    plugin = active_plugin_manager().loaded_plugin(modname, plugin_id)
    return None if plugin is None else plugin.config


def conversion_defaults(
    fmt: Any, source: Any = None, options: Mapping[str, object] = frozendict(), /,
) -> Mapping[str, OptionValue]:
    '''Return the conversion options configured for a ROM format by the plugin of the active plugin manager that provides it.

       `source` and `options` are as described for `FormatPluginConfig.conversion_defaults()`. An empty mapping is
       returned if none are configured, or if the plugin is not loaded. See `active_plugin_manager()`.'''
    provider = active_plugin_manager().format_provider(fmt)

    if provider is None:
        return frozendict()

    if isinstance(provider.config, FormatPluginConfig):
        return provider.config.conversion_defaults(fmt, source, options)

    configured: Mapping[str, Mapping[str, OptionValue]] = getattr(provider.config, 'conversion', frozendict())
    return configured.get(fmt.META.id, frozendict())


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


def unload_plugin(modname: str, plugin_id: str) -> None:
    '''Unload a plugin using `PLUGIN_MANAGER`. See `PluginManager.unload_plugin()`.'''
    PLUGIN_MANAGER.unload_plugin(modname, plugin_id)


def reload_plugin(modname: str, plugin_id: str, config: _ConfigValues | _Keep = KEEP) -> None:
    '''Reload a plugin using `PLUGIN_MANAGER`. See `PluginManager.reload_plugin()`.'''
    PLUGIN_MANAGER.reload_plugin(modname, plugin_id, config)


def reload_plugins(changes: Mapping[tuple[str, str], _ConfigValues | _Keep]) -> None:
    '''Reload plugins using `PLUGIN_MANAGER`. See `PluginManager.reload_plugins()`.'''
    PLUGIN_MANAGER.reload_plugins(changes)


def unload_plugin_module(modname: str, *, disable: bool = False) -> None:
    '''Unload a plugin module using `PLUGIN_MANAGER`. See `PluginManager.unload_plugin_module()`.'''
    PLUGIN_MANAGER.unload_plugin_module(modname, disable=disable)


def reload_plugin_module(
    modname: str,
    config: Mapping[str, Mapping[str, Any]] = frozendict(),
    exclude: Collection[str] = (),
) -> None:
    '''Reload a plugin module using `PLUGIN_MANAGER`. See `PluginManager.reload_plugin_module()`.'''
    PLUGIN_MANAGER.reload_plugin_module(modname, config, exclude)


__all__: Final = (
    'BUILTIN_MODULES',
    'KEEP',
    'PLUGIN_API_VERSION',
    'PLUGIN_ENTRY_POINT_GROUP',
    'PLUGIN_MANAGER',
    'PATH_OPTION',
    'FritPlugin',
    'FormatPlugin',
    'FormatPluginConfig',
    'FormatRegistry',
    'FritPluginModule',
    'PluginConfigRequirement',
    'PluginException',
    'PluginInfo',
    'PluginKind',
    'PluginManager',
    'PluginModuleInfo',
    'PluginRef',
    'ROMInfoCacheAction',
    'PluginReloadError',
    'PluginState',
    'PluginUnavailable',
    'TrackedRegistry',
    'ValidatedPluginModule',
    'discover_plugin_modules',
    'format_plugin',
    'load_plugin_module',
    'load_plugins',
    'path_options',
    'reload_plugin',
    'reload_plugin_module',
    'reload_plugins',
    'unload_plugin',
    'unload_plugin_module',
    'validate_format_options',
    'validate_format_priorities',
    'validate_plugin_module',
    'active_plugin_manager',
    'conversion_defaults',
    'active_plugin_config',
)
