# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Discovery and description of plugin modules for `plugins` and `config setup`.

Plugin modules are imported to describe them, but their plugins are not initialized or loaded, so describing them has no
effect on the plugin manager.
'''

from dataclasses import dataclass
from enum import Enum, unique
from typing import TYPE_CHECKING
lazy import importlib
lazy import importlib.util

lazy from collections.abc import Mapping

lazy from frit.core.plugin import PLUGIN_MANAGER, FormatPlugin, FritPluginModule, discover_plugin_modules

lazy from ._document import UNSET, Document, Option, dataclass_options, get_value

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Final

#: Modules that add default plugin modules to `PLUGIN_MANAGER` when imported, keyed by the package that provides them.
_DEFAULT_MODULE_PROVIDERS: Final = frozendict({'frit.core.dat': 'frit.core.dat.registry'})


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginDescription:
    '''A plugin provided by a plugin module.'''
    plugin_id: str
    #: User-friendly name of the plugin.
    name: str
    #: Options accepted by the plugin.
    options: tuple[Option, ...]
    #: Configuration dataclass of the plugin, or `None` if it does not accept configuration.
    config: type | None
    #: Options needed for particular functionality, keyed by option name.
    config_requirements: frozendict[str, str]


@dataclass(frozen=True, slots=True, kw_only=True)
class ModuleDescription:
    '''A plugin module, or a module listed in the configuration that is not a usable plugin module.'''
    module: str
    #: User-friendly name of the module, or `None` if it could not be loaded.
    name: str | None = None
    #: User-friendly version of the module, or `None` if it could not be loaded.
    version: str | None = None
    #: Whether the module is loaded by default, or advertised by an installed distribution.
    available: bool = False
    #: Plugins provided by the module, keyed by plugin ID.
    plugins: frozendict[str, PluginDescription] = frozendict()
    #: Why the module could not be loaded, or `None` if it could be.
    error: str | None = None


def _describe_plugin(plugin_id: str, plugin: type, *, include_options: bool) -> PluginDescription:
    meta = getattr(plugin, 'META', None)
    config = getattr(meta, 'config', None)
    return PluginDescription(
        plugin_id=plugin_id,
        name=str(getattr(meta, 'name', plugin_id)),
        options=dataclass_options(config, hide_secrets=not issubclass(plugin, FormatPlugin))
        if include_options and config is not None else (),
        config=config,
        config_requirements=getattr(meta, 'config_requirements', frozendict()),
    )


def describe_module(module: str, *, available: bool = False, include_options: bool = True) -> ModuleDescription:
    '''Import the plugin module `module` and describe it, recording why it is not usable instead if it cannot be imported.'''
    try:
        ref = importlib.import_module(module)
    except Exception as e:  # noqa: BLE001
        # Plugin modules may fail to import in any way, which is reported to the user instead.
        return ModuleDescription(module=module, available=available, error=f'cannot be imported: {e}')

    if not isinstance(ref, FritPluginModule) or not isinstance(ref.FRIT_PLUGINS, Mapping):
        return ModuleDescription(module=module, available=available, error='is not a FRIT plugin module')

    return ModuleDescription(
        module=module,
        name=str(ref.FRIT_PLUGIN_MODULE_NAME),
        version=str(ref.FRIT_PLUGIN_VERSION),
        available=available,
        plugins=frozendict({
            pid: _describe_plugin(pid, cls, include_options=include_options)
            for pid, cls in ref.FRIT_PLUGINS.items() if isinstance(pid, str)
        }),
    )


def describe_modules(configured: Iterable[str] = (), *, include_options: bool = True) -> dict[str, ModuleDescription]:
    '''Describe the plugin modules that are loaded by default, advertised by installed distributions, or `configured`.

    Modules are returned in the order `frit.config.load_plugin_modules()` considers them, except that the `configured`
    modules that are not otherwise available come last. Pass `include_options=False` to read plugin metadata without
    evaluating configuration dataclass defaults and annotations.
    '''
    for package, provider in _DEFAULT_MODULE_PROVIDERS.items():
        if importlib.util.find_spec(package) is not None:
            importlib.import_module(provider)

    available = dict.fromkeys((*PLUGIN_MANAGER.default_modules, *discover_plugin_modules()))
    return {
        module: describe_module(module, available=module in available, include_options=include_options)
        for module in dict.fromkeys((*available, *configured))
    }


@unique
class State(Enum):
    '''Whether a plugin module or plugin is enabled by a configuration document, as described to users.'''
    __slots__ = ()
    DEFAULT = 'enabled (default)'
    ENABLED = 'enabled'
    CONFIGURED = 'enabled, with settings'
    DISABLED = 'disabled'
    MODULE_DISABLED = 'disabled with its module'


def _state(value: object) -> State:
    if value is UNSET:
        return State.DEFAULT
    if value is False or value is None:
        return State.DISABLED
    return State.CONFIGURED if isinstance(value, dict) and value else State.ENABLED


def module_state(doc: Document, module: str) -> State:
    '''Return whether `module` is enabled by `doc`.'''
    return _state(get_value(doc, ('plugins', module)))


def plugin_state(doc: Document, module: str, plugin_id: str) -> State:
    '''Return whether the plugin `plugin_id` of `module` is enabled by `doc`.'''
    if module_state(doc, module) is State.DISABLED:
        return State.MODULE_DISABLED
    return _state(get_value(doc, ('plugins', module, plugin_id)))


def plugin_errors(doc: Mapping[str, object], modules: Mapping[str, ModuleDescription]) -> list[str]:
    '''Return descriptions of the plugin options in `doc` that the plugins described by `modules` do not accept.

    `doc` is a configuration document, or any other mapping whose `plugins` key holds the `plugins` section of a
    configuration, such as that of a loaded `frit.config.Config`. Plugins that are not provided by their module, and
    modules that are not described, are not checked, as frit only warns about them.
    '''
    settings = doc.get('plugins')
    if not isinstance(settings, Mapping):
        return []

    errors = []
    for module, plugins in settings.items():
        description = modules.get(module)
        if description is None or not isinstance(plugins, Mapping):
            continue
        for plugin_id, values in plugins.items():
            plugin = description.plugins.get(plugin_id)
            if plugin is None or not isinstance(values, Mapping):
                continue
            if plugin.config is None:
                if values:
                    errors.append(f'plugins.{module}.{plugin_id}: the plugin does not accept any options')
                continue
            try:
                plugin.config(**values)
            except Exception as e:  # noqa: BLE001
                # Configuration dataclasses of plugins may reject values in any way.
                errors.append(f'plugins.{module}.{plugin_id}: {e}')
    return errors
