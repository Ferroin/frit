# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM database file formats.

   This package is the plugin module providing the built-in database
   formats, with one plugin for each format module, named after that
   module, which is only imported when its plugin is loaded. The plugins
   are loaded when frit.dat.registry.DATABASE_REGISTRY is first read.

   The frit DAT cache format is used by the DAT disk cache, so it cannot be
   disabled. Importing this package registers it as a required format. The
   libretro RDB plugin is unavailable unless its optional dependencies are
   installed.'''

from importlib.util import find_spec
from typing import TYPE_CHECKING, Self

from frit.core.plugin import PLUGIN_API_VERSION, FormatPlugin, PluginKind, PluginUnavailable, format_plugin
from frit.core.version import VERSION

from .frit_cache import DATCache
from ..registry import DATABASE_REGISTRY
lazy from . import ares_bml, bizhawk_gamedb, clrmamepro, doscenter, frit_cache, logiqx, openmsx, ra_json, smdb

if TYPE_CHECKING:
    from typing import Final

LIBRETRO_RDB_AVAILABLE: Final = find_spec('msgpack') is not None
'''Whether the libretro RDB format is available, which requires the msgpack package from the `libretro` extra.'''

DATABASE_REGISTRY.register(DATCache, required=True)


class _LibretroRDBPlugin(
    FormatPlugin,
    name='Built-in libretro_rdb database formats',
    kind=PluginKind.DAT,
    registry=lambda: DATABASE_REGISTRY,
    modules=(f'{__name__}.libretro_rdb',),
):
    '''Plugin providing the libretro RDB format, which is unavailable unless msgpack is installed.'''
    __slots__ = ()

    def __init__(self: Self, config: None) -> None:
        if not LIBRETRO_RDB_AVAILABLE:
            raise PluginUnavailable('The libretro RDB format requires the msgpack package from the libretro extra.')

        super().__init__(config)


FRIT_PLUGIN_API_VERSION: Final = PLUGIN_API_VERSION
FRIT_PLUGIN_MODULE_NAME: Final = 'Built-in database formats'
FRIT_PLUGIN_VERSION: Final = VERSION
FRIT_PLUGINS: Final[frozendict[str, type[FormatPlugin]]] = frozendict({
    **{
        module: format_plugin(
            module,
            module=__name__,
            name=f'Built-in {module} database formats',
            kind=PluginKind.DAT,
            registry=lambda: DATABASE_REGISTRY,
            modules=(f'{__name__}.{module}',),
        )
        for module in ('ares_bml', 'bizhawk_gamedb', 'clrmamepro', 'doscenter', 'logiqx', 'openmsx', 'ra_json', 'smdb')
    },
    'libretro_rdb': _LibretroRDBPlugin,
})

__all__: Final = (
    'FRIT_PLUGINS',
    'FRIT_PLUGIN_API_VERSION',
    'FRIT_PLUGIN_MODULE_NAME',
    'FRIT_PLUGIN_VERSION',
    'LIBRETRO_RDB_AVAILABLE',
    'ares_bml',
    'bizhawk_gamedb',
    'clrmamepro',
    'doscenter',
    'frit_cache',
    'logiqx',
    'openmsx',
    'ra_json',
    'smdb',
)
