# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Discovery, description, and checking of plugin modules, shared by the frontends.

Plugin modules are imported to describe them, but their plugins are not initialized or loaded, so describing them has no
effect on the plugin manager.
'''

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import importlib

lazy from collections.abc import Mapping

lazy from frit.core.plugin import (
    PLUGIN_MANAGER,
    FormatPlugin,
    PluginException,
    discover_plugin_modules,
    validate_format_priorities,
    validate_plugin_module,
)

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Final

    from frit.config import Config

__all__: Final = (
    'ModuleDescription',
    'PluginDescription',
    'describe_module',
    'describe_modules',
    'plugin_errors',
    'plugin_problems',
    'plugin_report',
)


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginDescription:
    '''A plugin provided by a plugin module.'''
    plugin_id: str
    #: The plugin class.
    plugin: type
    #: User-friendly name of the plugin.
    name: str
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


def _describe_plugin(plugin_id: str, plugin: type) -> PluginDescription:
    meta = getattr(plugin, 'META', None)
    return PluginDescription(
        plugin_id=plugin_id,
        plugin=plugin,
        name=str(getattr(meta, 'name', plugin_id)),
        config=getattr(meta, 'config', None),
        config_requirements=frozendict(getattr(meta, 'config_requirements', frozendict())),
    )


def describe_module(module: str, *, available: bool = False) -> ModuleDescription:
    '''Import the plugin module `module` and describe it, recording why it is not usable instead if it cannot be imported.'''
    try:
        imported = importlib.import_module(module)
    except Exception as e:  # noqa: BLE001
        # Plugin modules may fail to import in any way, which is reported to the user instead.
        return ModuleDescription(module=module, available=available, error=f'cannot be imported: {e}')

    try:
        ref = validate_plugin_module(module, imported)
    except PluginException as e:
        return ModuleDescription(module=module, available=available, error=str(e))

    return ModuleDescription(
        module=module,
        name=str(ref.FRIT_PLUGIN_MODULE_NAME),
        version=str(ref.FRIT_PLUGIN_VERSION),
        available=available,
        plugins=frozendict({pid: _describe_plugin(pid, cls) for pid, cls in ref.FRIT_PLUGINS.items()}),
    )


def describe_modules(configured: Iterable[str] = ()) -> dict[str, ModuleDescription]:
    '''Describe the plugin modules that are loaded by default, advertised by installed distributions, or `configured`.

    Modules are returned in the order `frit.config.load_plugin_modules()` considers them, except that the `configured`
    modules that are not otherwise available come last.
    '''
    available = dict.fromkeys((*PLUGIN_MANAGER.default_modules, *discover_plugin_modules()))
    return {
        module: describe_module(module, available=module in available)
        for module in dict.fromkeys((*available, *configured))
    }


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
                config = plugin.config(**values)
                if issubclass(plugin.plugin, FormatPlugin):
                    validate_format_priorities(plugin.plugin, config)
            except Exception as e:  # noqa: BLE001
                # Plugin configuration and format imports can fail in several ways.
                errors.append(f'plugins.{module}.{plugin_id}: {e}')
    return errors


def plugin_problems(config: Config) -> tuple[list[str], list[str]]:
    '''Return the errors and warnings in the `plugins` section of `config`.

       The modules enabled in the section are imported to check it, but
       format declarations are imported as needed to check priorities. The
       plugins are not initialized or loaded. Modules that cannot be
       imported or are not plugin modules, and plugin options that the
       plugins do not accept, are errors, as frit fails to start or to load
       the plugin with them. Plugin IDs that their module does not provide
       are warnings, as frit only warns about them.'''
    modules = {
        module: describe_module(module)
        for module, settings in config.plugins.items() if settings is not False and settings is not None
    }
    errors = [f'plugins.{module}: the module {x.error}' for module, x in modules.items() if x.error is not None]
    errors += plugin_errors({'plugins': config.plugins}, modules)
    warnings = [
        f'plugins.{module}.{plugin_id}: the module does not provide this plugin'
        for module, description in modules.items() if description.error is None
        and isinstance(settings := config.plugins[module], Mapping)
        for plugin_id in settings if plugin_id not in description.plugins
    ]
    return errors, warnings


def plugin_report(config: Config) -> dict[str, object]:
    '''Describe the available and configured plugin modules, their plugins, and their configuration status.

       Disabled modules and plugins are included. Option values are not
       reported, only whether each option needed for particular
       functionality was specified, along with a description of that
       functionality.'''
    settings = config.plugins
    report: dict[str, object] = {}

    for module, description in describe_modules(settings).items():
        module_settings = settings.get(module, True)
        enabled = module_settings is not False and module_settings is not None
        entries: dict[str, object] = {}

        for plugin_id, plugin in description.plugins.items():
            plugin_settings = module_settings.get(plugin_id, True) if isinstance(module_settings, Mapping) else enabled
            entries[plugin_id] = {
                'name': plugin.name,
                'status': 'disabled' if plugin_settings is False or plugin_settings is None else 'enabled',
                'config_requirements': {
                    option: {
                        'status': 'specified' if isinstance(plugin_settings, Mapping) and option in plugin_settings else 'unspecified',
                        'description': detail,
                    }
                    for option, detail in plugin.config_requirements.items()
                },
            }

        report[module] = {
            'name': description.name,
            'version': description.version,
            'status': 'enabled' if enabled else 'disabled',
            'plugins': entries,
            **({'error': description.error} if description.error is not None else {}),
        }

    return report
