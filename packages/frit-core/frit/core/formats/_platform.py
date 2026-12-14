# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Platform names for ROM formats.'''

from enum import StrEnum, unique
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final


@unique
class Platform(StrEnum):
    '''Enumeration of the platforms that ROM formats are for.

       The values are the user-facing names of the platforms, as reported
       in the `platform` metadata of ROM formats.

       `UNKNOWN` indicates that the platform cannot be determined, and is
       used by fallback formats that are not specific to any platform.'''
    THREEDO = '3DO Interactive Multiplayer'
    AMSTRAD_CPC = 'Amstrad CPC'
    AMSTRAD_GX4000 = 'Amstrad GX4000 / CPC Plus'
    APPLE_II = 'Apple II'
    ARCADE = 'Arcade'
    ARDUBOY = 'Arduboy'
    ARDUBOY_FX = 'Arduboy FX'
    ATARI_2600 = 'Atari 2600'
    ATARI_5200 = 'Atari 5200'
    ATARI_7800 = 'Atari 7800'
    ATARI_JAGUAR = 'Atari Jaguar'
    ATARI_JAGUAR_CD = 'Atari Jaguar CD'
    ATARI_LYNX = 'Atari Lynx'
    AUDIO_CD = 'Audio CD'
    BD_VIDEO = 'BD-Video'
    BANDAI_SUFAMI_TURBO = 'Bandai Sufami Turbo'
    BANDAI_WONDERSWAN = 'Bandai WonderSwan'
    BANDAI_WONDERSWAN_COLOR = 'Bandai WonderSwan Color'
    BYTEPUSHER = 'BytePusher'
    CD_EG = 'CD+EG'
    CD_G = 'CD+G'
    COLECO_COLECOVISION = 'Coleco ColecoVision'
    DOOM = 'DOOM Engine'
    DVD_VIDEO = 'DVD Video'
    ELEKTOR_TV_GAMES_COMPUTER = 'Elektor TV Games Computer'
    EMERSON_ARCADIA_2001 = 'Emerson Arcadia 2001'
    ENHANCED_CD = 'Enhanced CD'
    FAIRCHILD_CHANNEL_F = 'Fairchild Channel F'
    FUJITSU_FM_TOWNS = 'Fujitsu FM Towns'
    GCE_VECTREX = 'GCE Vectrex'
    INTERTON_VC_4000 = 'Interton VC 4000'
    MSX = 'MSX'
    MAGNAVOX_ODYSSEY_2 = 'Magnavox Odyssey² / Philips Videopac'
    MATTEL_INTELLIVISION = 'Mattel Intellivision'
    MICROSOFT_XBOX = 'Microsoft Xbox'
    NEC_PC_ENGINE = 'NEC PC Engine / TurboGrafx-16'
    NEC_PC_ENGINE_CD = 'NEC PC Engine CD-ROM² / TurboGrafx-CD'
    NEC_PC_ENGINE_SUPERGRAFX = 'NEC PC Engine SuperGrafx'
    NEC_PC_FX = 'NEC PC-FX'
    NEC_PC_8000_8800 = 'NEC PC-8000 / PC-8800'
    NINTENDO_3DS = 'Nintendo 3DS'
    NINTENDO_64 = 'Nintendo 64'
    NINTENDO_DS = 'Nintendo DS'
    NINTENDO_DSI = 'Nintendo DSi'
    NINTENDO_ENTERTAINMENT_SYSTEM = 'Nintendo Entertainment System / Family Computer'
    NINTENDO_FAMICOM_DISK_SYSTEM = 'Nintendo Famicom Disk System'
    NINTENDO_GAME_BOY = 'Nintendo Game Boy'
    NINTENDO_GAME_BOY_ADVANCE = 'Nintendo Game Boy Advance'
    NINTENDO_GAME_BOY_COLOR = 'Nintendo Game Boy Color'
    NINTENDO_GAMECUBE = 'Nintendo GameCube'
    NINTENDO_POKEMON_MINI = 'Nintendo Pokemon Mini'
    NINTENDO_SATELLAVIEW = 'Nintendo Satellaview'
    NINTENDO_VIRTUAL_BOY = 'Nintendo Virtual Boy'
    NINTENDO_WII = 'Nintendo Wii'
    PICO_8 = 'PICO-8'
    PHILIPS_CD_I = 'Philips CD-i'
    PHOTO_CD = 'Photo CD'
    SNK_NEO_GEO_AES = 'SNK Neo Geo AES'
    SNK_NEO_GEO_CD = 'SNK Neo Geo CD'
    SNK_NEO_GEO_POCKET = 'SNK Neo Geo Pocket'
    SNK_NEO_GEO_POCKET_COLOR = 'SNK Neo Geo Pocket Color'
    SEGA_32X = 'Sega 32X'
    SEGA_DREAMCAST = 'Sega Dreamcast'
    SEGA_GAME_GEAR = 'Sega Game Gear'
    SEGA_MASTER_SYSTEM = 'Sega Master System / Mark III'
    SEGA_MEGA_CD = 'Sega Mega CD / Sega CD'
    SEGA_MEGA_DRIVE = 'Sega Mega Drive / Genesis'
    SEGA_PICO = 'Sega Pico'
    SEGA_SG_1000 = 'Sega SG-1000 / SC-3000'
    SEGA_SATURN = 'Sega Saturn'
    SEGA_TERA_DRIVE = 'Sega Tera Drive'
    SINCLAIR_ZX80 = 'Sinclair ZX80'
    SINCLAIR_ZX81 = 'Sinclair ZX81'
    SINCLAIR_ZX_SPECTRUM = 'Sinclair ZX Spectrum'
    TIMEX_TS2068 = 'Timex Sinclair 2068 / TC2068'
    SONY_PLAYSTATION = 'Sony PlayStation'
    SONY_PLAYSTATION_2 = 'Sony PlayStation 2'
    SONY_PLAYSTATION_PORTABLE = 'Sony PlayStation Portable'
    SUPER_AUDIO_CD = 'Super Audio CD'
    SUPER_NINTENDO_ENTERTAINMENT_SYSTEM = 'Super Nintendo Entertainment System / Super Famicom'
    SUPER_VIDEO_CD = 'Super Video CD'
    TIC_80 = 'TIC-80'
    UNKNOWN = 'Unknown'
    UZEBOX = 'Uzebox'
    VIDEO_CD = 'Video CD'
    WASM_4 = 'WASM-4'
    WATARA_SUPERVISION = 'Watara Supervision'
    CHAILOVE = 'ChaiLove'
    CHIP8 = 'CHIP-8 / S-CHIP / XO-CHIP'
    JAVA_ME = 'Java ME'
    LOWRESNX = 'LowRes NX'
    LUTRO = 'Lutro'
    MADRIGAL = 'Handheld electronic games'
    PALM_OS = 'Palm OS'
    VIRCON32 = 'Vircon32'
    WELBACK_MEGA_DUCK = 'Welback Mega Duck / Cougar Boy'


__all__: Final = (
    'Platform',
)
