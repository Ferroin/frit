# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Loading of the plugin modules selected by the `plugins` section of the configuration.'''

import logging

from typing import TYPE_CHECKING

lazy from frit.core.plugin import PLUGIN_MANAGER, PluginException, PluginManager, discover_plugin_modules

lazy from .loader import ConfigError

if TYPE_CHECKING:
    from typing import Final

    from .model import Config

_LOGGER: Final = logging.getLogger(__name__)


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
    `false` was already loaded. Failures to load advertised modules that are not listed are logged as warnings instead.
    '''
    manager = PLUGIN_MANAGER if manager is None else manager
    configured = config.plugins
    defaults = manager.default_modules
    modules = dict.fromkeys((*defaults, *configured, *discover_plugin_modules()))

    for modname in modules:
        settings = configured.get(modname, True)

        if settings is False or settings is None:
            _LOGGER.info(f'Plugin module {modname} is disabled by the configuration.')

            try:
                manager.disable_module(modname)
            except PluginException as e:
                raise ConfigError(f'Failed to disable plugin module {modname}: {e}') from e

            continue

        plugins = {} if settings is True else settings
        plugin_config = {pid: value for pid, value in plugins.items() if not isinstance(value, bool) and value is not None}
        exclude = tuple(pid for pid, value in plugins.items() if value is False or value is None)

        try:
            manager.load_plugin_module(modname, plugin_config, exclude)
        except Exception as e:
            if modname in configured or modname in defaults:
                raise ConfigError(f'Failed to load plugin module {modname}: {e}') from e

            _LOGGER.warning(f'Failed to load advertised plugin module {modname}: {e}')


__all__: Final = (
    'load_plugin_modules',
)
