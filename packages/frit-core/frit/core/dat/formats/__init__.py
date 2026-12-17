# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM database file formats.

   This package is the plugin module providing the built-in database
   formats, with one plugin for each format module, named after that
   module, which is only imported when its plugin is loaded. The plugins
   are loaded when frit.core.dat.registry.DATABASE_REGISTRY is first read.
   It is one of frit.core.plugin.BUILTIN_MODULES, like the other built-in
   plugin modules of frit.core.

   The frit DAT cache format is used by the DAT disk cache, so it cannot be
   disabled. Importing this package registers it as a required format.'''

from typing import TYPE_CHECKING

from frit.core.plugin import FormatPlugin, PluginKind, format_plugin
from frit.core.version import VERSION

from .frit_cache import DATCache
from ..registry import DATABASE_REGISTRY
lazy from . import ares_bml, bizhawk_gamedb, clrmamepro, doscenter, fdat, frit_cache, libretro_rdb, logiqx, mame_listxml, openmsx, ra_json, smdb

if TYPE_CHECKING:
    from typing import Final

DATABASE_REGISTRY.register(DATCache, required=True)

FRIT_PLUGIN_API_MIN_VERSION: Final = (1, 0)
FRIT_PLUGIN_MODULE_NAME: Final = 'Built-in database formats'
FRIT_PLUGIN_VERSION: Final = VERSION
FRIT_PLUGINS: Final[frozendict[str, type[FormatPlugin]]] = frozendict({
    module: format_plugin(
        module,
        module=__name__,
        name=f'Built-in {module} database formats',
        kind=PluginKind.DAT,
        registry=lambda: DATABASE_REGISTRY,
        modules=(f'{__name__}.{module}',),
    )
    for module in (
        'ares_bml', 'bizhawk_gamedb', 'clrmamepro', 'doscenter', 'fdat', 'libretro_rdb', 'logiqx', 'mame_listxml', 'openmsx', 'ra_json',
        'smdb',
    )
})

__all__: Final = (
    'FRIT_PLUGINS',
    'FRIT_PLUGIN_API_MIN_VERSION',
    'FRIT_PLUGIN_MODULE_NAME',
    'FRIT_PLUGIN_VERSION',
    'ares_bml',
    'bizhawk_gamedb',
    'clrmamepro',
    'doscenter',
    'fdat',
    'frit_cache',
    'libretro_rdb',
    'logiqx',
    'mame_listxml',
    'openmsx',
    'ra_json',
    'smdb',
)
