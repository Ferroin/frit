# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container support code for frit.core.file.

   This package is also the plugin module providing the built-in container
   formats, with one plugin for each container format module, named after
   that module. The modules are only imported when their plugin is loaded,
   which happens when `REGISTRY` is first read.'''

from typing import TYPE_CHECKING

from ...plugin import PLUGIN_API_VERSION, PluginKind, format_plugin
from ...version import VERSION
lazy from . import arj, bzip2, cab, gzip, lha, rar, seven_zip, tar, xar, xz, zip, zstd
lazy from ...registry import CONTAINER_REGISTRY as REGISTRY

if TYPE_CHECKING:
    from typing import Final

#: The container format modules, in the order their plugins are loaded.
_MODULES: Final = ('arj', 'bzip2', 'cab', 'gzip', 'lha', 'rar', 'seven_zip', 'tar', 'xar', 'xz', 'zip', 'zstd')

FRIT_PLUGIN_API_VERSION: Final = PLUGIN_API_VERSION
FRIT_PLUGIN_MODULE_NAME: Final = 'Built-in container formats'
FRIT_PLUGIN_VERSION: Final = VERSION
FRIT_PLUGINS: Final = frozendict({
    module: format_plugin(
        module,
        module=__name__,
        name=f'Built-in {module} container formats',
        kind=PluginKind.CONTAINER,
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
    'arj',
    'bzip2',
    'cab',
    'gzip',
    'lha',
    'rar',
    'seven_zip',
    'tar',
    'xar',
    'xz',
    'zip',
    'zstd',
)
