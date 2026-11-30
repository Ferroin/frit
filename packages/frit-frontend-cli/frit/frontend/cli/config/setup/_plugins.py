# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Plugin module state and plugin options for `config setup`.

Plugin modules are described by `frit.frontend._common.plugins`, which imports them without initializing or loading
their plugins, so describing them has no effect on the plugin manager.
'''

from enum import Enum, unique
from functools import cache
from typing import TYPE_CHECKING

lazy from frit.core.plugin import FormatPlugin
lazy from frit.frontend._common.plugins import describe_module, describe_modules, plugin_errors

lazy from ._document import UNSET, Document, Option, dataclass_options, get_value

if TYPE_CHECKING:
    from typing import Final

    from frit.frontend._common.plugins import PluginDescription

__all__: Final = (
    'State',
    'describe_module',
    'describe_modules',
    'module_state',
    'plugin_errors',
    'plugin_options',
    'plugin_state',
)


@cache
def plugin_options(plugin: PluginDescription) -> tuple[Option, ...]:
    '''Return the options accepted by `plugin`, evaluating its configuration dataclass the first time.

       The options of plugins other than format plugins that are excluded
       from the representation of their configuration dataclass are secret.'''
    if plugin.config is None:
        return ()
    return dataclass_options(plugin.config, hide_secrets=not issubclass(plugin.plugin, FormatPlugin))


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
