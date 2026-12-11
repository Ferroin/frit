# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Mapping of frit ROM platforms to RetroAchievements console IDs.

   Console IDs are the `RC_CONSOLE_*` values defined by `rc_consoles.h` in
   RetroAchievements' rcheevos library, which are also the system IDs used by
   the RetroAchievements web API.'''

from typing import TYPE_CHECKING

from frit.core.formats._platform import Platform

if TYPE_CHECKING:
    from typing import Final

CONSOLE_IDS: Final = frozendict({
    Platform.THREEDO: 43,
    Platform.AMSTRAD_CPC: 37,
    Platform.APPLE_II: 38,
    Platform.ARCADE: 27,
    Platform.ARDUBOY: 71,
    Platform.ARDUBOY_FX: 71,
    Platform.ATARI_2600: 25,
    Platform.ATARI_5200: 50,
    Platform.ATARI_7800: 51,
    Platform.ATARI_JAGUAR: 17,
    Platform.ATARI_JAGUAR_CD: 77,
    Platform.ATARI_LYNX: 13,
    Platform.BANDAI_SUFAMI_TURBO: 3,
    Platform.BANDAI_WONDERSWAN: 53,
    Platform.BANDAI_WONDERSWAN_COLOR: 53,
    Platform.COLECO_COLECOVISION: 44,
    Platform.ELEKTOR_TV_GAMES_COMPUTER: 75,
    Platform.EMERSON_ARCADIA_2001: 73,
    Platform.FAIRCHILD_CHANNEL_F: 57,
    Platform.FUJITSU_FM_TOWNS: 58,
    Platform.GCE_VECTREX: 46,
    Platform.INTERTON_VC_4000: 74,
    Platform.MSX: 29,
    Platform.MAGNAVOX_ODYSSEY_2: 23,
    Platform.MATTEL_INTELLIVISION: 45,
    Platform.NEC_PC_ENGINE: 8,
    Platform.NEC_PC_ENGINE_CD: 76,
    Platform.NEC_PC_ENGINE_SUPERGRAFX: 8,
    Platform.NEC_PC_FX: 49,
    Platform.NEC_PC_8000_8800: 47,
    Platform.NINTENDO_64: 2,
    Platform.NINTENDO_DS: 18,
    Platform.NINTENDO_DSI: 78,
    Platform.NINTENDO_ENTERTAINMENT_SYSTEM: 7,
    Platform.NINTENDO_FAMICOM_DISK_SYSTEM: 81,
    Platform.NINTENDO_GAME_BOY: 4,
    Platform.NINTENDO_GAME_BOY_ADVANCE: 5,
    Platform.NINTENDO_GAME_BOY_COLOR: 6,
    Platform.NINTENDO_GAMECUBE: 16,
    Platform.NINTENDO_POKEMON_MINI: 24,
    Platform.NINTENDO_SATELLAVIEW: 3,
    Platform.NINTENDO_VIRTUAL_BOY: 28,
    Platform.NINTENDO_WII: 19,
    Platform.SNK_NEO_GEO_CD: 56,
    Platform.SNK_NEO_GEO_POCKET: 14,
    Platform.SNK_NEO_GEO_POCKET_COLOR: 14,
    Platform.SEGA_32X: 10,
    Platform.SEGA_DREAMCAST: 40,
    Platform.SEGA_GAME_GEAR: 15,
    Platform.SEGA_MASTER_SYSTEM: 11,
    Platform.SEGA_MEGA_CD: 9,
    Platform.SEGA_MEGA_DRIVE: 1,
    Platform.SEGA_PICO: 68,
    Platform.SEGA_SG_1000: 33,
    Platform.SEGA_SATURN: 39,
    Platform.SINCLAIR_ZX_SPECTRUM: 59,
    Platform.SONY_PLAYSTATION: 12,
    Platform.SONY_PLAYSTATION_2: 21,
    Platform.SONY_PLAYSTATION_PORTABLE: 41,
    Platform.SUPER_NINTENDO_ENTERTAINMENT_SYSTEM: 3,
    Platform.TIC_80: 65,
    Platform.UZEBOX: 80,
    Platform.WASM_4: 72,
    Platform.WATARA_SUPERVISION: 63,
    Platform.WELBACK_MEGA_DUCK: 69,
})
'''A mapping of platforms to the IDs of the RetroAchievements consoles their ROMs are hashed and identified for.

   Platforms that RetroAchievements has no console for are not included.
   Several platforms map to the same console where RetroAchievements
   covers them together, such as the WonderSwan and WonderSwan Color, or the Arduboy and
   Arduboy FX.'''


_ZX_SPECTRUM_ID: Final = CONSOLE_IDS[Platform.SINCLAIR_ZX_SPECTRUM]
MATCHABLE_CONSOLE_IDS: Final = frozenset(CONSOLE_IDS.values())


def console_id(platform: str, *, format_id: str | None = None) -> int | None:
    '''Return the RetroAchievements console ID for a platform and optional format.

       Geolith Neo Geo AES cartridges are indexed under Arcade.
    '''
    if platform == Platform.SNK_NEO_GEO_AES and format_id == 'snk-neo-geo-aes-neosd':
        return CONSOLE_IDS[Platform.ARCADE]
    try:
        return CONSOLE_IDS.get(Platform(platform))
    except ValueError:
        return None


def console_ids(platform: str, *, format_id: str) -> tuple[int, ...]:
    '''Return the candidate consoles for a readable ROM format in lookup order.'''
    primary = console_id(platform, format_id=format_id)
    if primary is None:
        return ()

    if platform == Platform.AMSTRAD_CPC and format_id in ('amstrad-cpc-dsk', 'amstrad-cpc-edsk'):
        # The on-disk formats are shared by the CPC and ZX Spectrum +3.
        return (primary, _ZX_SPECTRUM_ID)

    return (primary,)


__all__: Final = (
    'CONSOLE_IDS',
    'MATCHABLE_CONSOLE_IDS',
    'console_id',
    'console_ids',
)
