# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Filename parsing and the built-in naming plugin module.

   REGISTRY.parse_names() parses a name with every registered parser and
   returns the result of each one that matches, ordered by ascending numeric
   priority and then by parser ID. REGISTRY.parse_name() parses a name with
   the parser with a given ID.

   Third-party plugins can use FormatPlugin with PluginKind.NAMING, listing
   NameInfo subclasses in their parser modules' FORMATS tuples. A parser can
   supply a regex or override NameInfo._parse_fields(). Defining or importing
   a parser does not register it; registration belongs in plugin_load().
   The global registry loads naming plugins lazily when read.'''

from typing import Final

from ...plugin import PLUGIN_API_VERSION, PluginKind, format_plugin
from ...version import VERSION
lazy from . import nointro, redump, tosec
lazy from ._base import _REGISTRY as REGISTRY, NameInfo, NameInfoRegistry, NameInfoValue

_MODULES: Final = ('nointro', 'redump', 'tosec')

FRIT_PLUGIN_API_VERSION: Final = PLUGIN_API_VERSION
FRIT_PLUGIN_MODULE_NAME: Final = 'Built-in filename parsers'
FRIT_PLUGIN_VERSION: Final = VERSION
FRIT_PLUGINS: Final = frozendict({
    module: format_plugin(
        module,
        module=__name__,
        name=f'Built-in {module} filename parsers',
        kind=PluginKind.NAMING,
        registry=lambda: REGISTRY,
        modules=(f'{__name__}.{module}',),
    )
    for module in _MODULES
})

__all__: Final = (
    'FRIT_PLUGINS',
    'FRIT_PLUGIN_API_VERSION',
    'FRIT_PLUGIN_MODULE_NAME',
    'FRIT_PLUGIN_VERSION',
    'REGISTRY',
    'NameInfo',
    'NameInfoRegistry',
    'NameInfoValue',
    'nointro',
    'redump',
    'tosec',
)
