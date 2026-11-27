# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Built-in database plugins.

   This package is the plugin module providing the databases that frit
   manages itself, as described for frit.core.dat.plugin:

   - `libretro`: the libretro game database, provided by
     frit.core.dat.databases.libretro.LibretroDatabase.
   - `retroachievements`: the RetroAchievements game database, provided by
     frit.core.dat.databases.retroachievements.RetroAchievementsDatabase.

   It is a default module of frit.core.plugin.PLUGIN_MANAGER, added by
   frit.core.dat.registry.'''

from typing import TYPE_CHECKING

from frit.core.plugin import PLUGIN_API_VERSION
from frit.core.version import VERSION

from .libretro import LibretroDatabase
from .retroachievements import RetroAchievementsDatabase

if TYPE_CHECKING:
    from typing import Any, Final

    from frit.core.dat.plugin import DatabasePlugin

FRIT_PLUGIN_API_VERSION: Final = PLUGIN_API_VERSION
FRIT_PLUGIN_MODULE_NAME: Final = 'Built-in databases'
FRIT_PLUGIN_VERSION: Final = VERSION
FRIT_PLUGINS: Final[frozendict[str, type[DatabasePlugin[Any]]]] = frozendict({
    'libretro': LibretroDatabase,
    'retroachievements': RetroAchievementsDatabase,
})

__all__: Final = (
    'FRIT_PLUGINS',
    'FRIT_PLUGIN_API_VERSION',
    'FRIT_PLUGIN_MODULE_NAME',
    'FRIT_PLUGIN_VERSION',
    'LibretroDatabase',
    'RetroAchievementsDatabase',
)
