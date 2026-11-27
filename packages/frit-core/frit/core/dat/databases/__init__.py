# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Built-in database plugins.

   This package is the plugin module providing the databases that frit
   manages itself, as described for frit.core.dat.plugin:

   - `libretro`: the libretro game database, provided by
     frit.core.dat.databases.libretro.LibretroDatabasePlugin.
   - `retroachievements`: the RetroAchievements game database, provided by
     frit.core.dat.databases.retroachievements.RetroAchievementsDatabasePlugin.

   It is one of frit.core.plugin.BUILTIN_MODULES, so that frontends can
   configure it before it is first used.'''

from typing import TYPE_CHECKING

from frit.core.plugin import PLUGIN_API_VERSION
from frit.core.version import VERSION

from .libretro import LibretroDatabasePlugin
from .retroachievements import RetroAchievementsDatabasePlugin

if TYPE_CHECKING:
    from typing import Any, Final

    from frit.core.dat.plugin import DatabasePlugin

FRIT_PLUGIN_API_VERSION: Final = PLUGIN_API_VERSION
FRIT_PLUGIN_MODULE_NAME: Final = 'Built-in databases'
FRIT_PLUGIN_VERSION: Final = VERSION
FRIT_PLUGINS: Final[frozendict[str, type[DatabasePlugin[Any]]]] = frozendict({
    'libretro': LibretroDatabasePlugin,
    'retroachievements': RetroAchievementsDatabasePlugin,
})

__all__: Final = (
    'FRIT_PLUGINS',
    'FRIT_PLUGIN_API_VERSION',
    'FRIT_PLUGIN_MODULE_NAME',
    'FRIT_PLUGIN_VERSION',
    'LibretroDatabasePlugin',
    'RetroAchievementsDatabasePlugin',
)
