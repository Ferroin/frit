# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Built-in database plugins.

   This package is the plugin module providing the databases that frit
   manages itself, as described for frit.core.dat.plugin:

   - `bizhawk`: the game database of the BizHawk emulator, provided by
     frit.core.dat.databases.bizhawk.BizHawkDatabasePlugin.
   - `fbneo`: the DAT files of FinalBurn Neo, provided by
     frit.core.dat.databases.fbneo.FBNeoDatabasePlugin.
   - `libretro`: the libretro game database, provided by
     frit.core.dat.databases.libretro.LibretroDatabasePlugin.
   - `lost_level_archive`: the Lost Level Archive game database.
   - `mame`: the machine list of a locally installed copy of MAME,
     provided by frit.core.dat.databases.mame.MAMEDatabasePlugin.
   - `nointro`: the No-Intro game database.
   - `redump`: the Redump optical disc database.
   - `retroachievements`: the RetroAchievements game database, provided by
     frit.core.dat.databases.retroachievements.RetroAchievementsDatabasePlugin.
   - `tosec`: The Old School Emulation Center database.

   It is one of frit.core.plugin.BUILTIN_MODULES, so that frontends can
   configure it before it is first used.'''

from typing import TYPE_CHECKING

from frit.core.plugin import PLUGIN_API_VERSION
from frit.core.version import VERSION

from .bizhawk import BizHawkDatabasePlugin
from .fbneo import FBNeoDatabasePlugin
from .libretro import LibretroDatabasePlugin
from .lost_level_archive import LostLevelArchiveDatabasePlugin
from .mame import MAMEDatabasePlugin
from .nointro import NoIntroDatabasePlugin
from .redump import RedumpDatabasePlugin
from .retroachievements import RetroAchievementsDatabasePlugin
from .tosec import TOSECDatabasePlugin

if TYPE_CHECKING:
    from typing import Any, Final

    from frit.core.dat.plugin import DatabasePlugin

FRIT_PLUGIN_API_VERSION: Final = PLUGIN_API_VERSION
FRIT_PLUGIN_MODULE_NAME: Final = 'Built-in databases'
FRIT_PLUGIN_VERSION: Final = VERSION
FRIT_PLUGINS: Final[frozendict[str, type[DatabasePlugin[Any]]]] = frozendict({
    'bizhawk': BizHawkDatabasePlugin,
    'fbneo': FBNeoDatabasePlugin,
    'libretro': LibretroDatabasePlugin,
    'lost_level_archive': LostLevelArchiveDatabasePlugin,
    'mame': MAMEDatabasePlugin,
    'nointro': NoIntroDatabasePlugin,
    'redump': RedumpDatabasePlugin,
    'retroachievements': RetroAchievementsDatabasePlugin,
    'tosec': TOSECDatabasePlugin,
})

__all__: Final = (
    'BizHawkDatabasePlugin',
    'FBNeoDatabasePlugin',
    'FRIT_PLUGINS',
    'FRIT_PLUGIN_API_VERSION',
    'FRIT_PLUGIN_MODULE_NAME',
    'FRIT_PLUGIN_VERSION',
    'LibretroDatabasePlugin',
    'LostLevelArchiveDatabasePlugin',
    'MAMEDatabasePlugin',
    'NoIntroDatabasePlugin',
    'RedumpDatabasePlugin',
    'RetroAchievementsDatabasePlugin',
    'TOSECDatabasePlugin',
)
