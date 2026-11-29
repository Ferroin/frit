# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Nintendo ROMs.'''

from typing import TYPE_CHECKING

lazy from .ds import (
    DSiEnhancedHeader,
    DSiEnhancedSuperCardHeader,
    DSiHeader,
    DSiSuperCardHeader,
    NDSHeader,
    NDSSuperCardHeader,
    NintendoDS,
    NintendoDSi,
    NintendoDSiDigital,
    NintendoDSiDigitalSuperCard,
    NintendoDSiSuperCard,
    NintendoDSiTAD,
    NintendoDSSuperCard,
    SuperCardHeader,
)
lazy from .fds import FDS, FDSFWNES, FDSQD, FDSQDTNES, FDSDiskInfoHeader, QDDiskInfoHeader, TNESFDSHeader, TNESQDDiskInfoHeader
lazy from .gameboy import GameBoy, GameBoyColor, GBHeader
lazy from .gamecube import NINTENDO_GAMECUBE, GameCubeCISO, GameCubeGCZ, GameCubeISO, GameCubeRVZ, GameCubeWIA
lazy from .gba import GameBoyAdvance, GBAHeader
lazy from .n3ds import Nintendo3DSCCI, Nintendo3DSZCCI
lazy from .n64 import N64, N64DD, N64BSHeader, N64ByteSwapped, N64LittleEndian, N64LittleEndianHeader, N64Native, N64NativeHeader
lazy from .nes import TNES, UNIF, TNESHeader, UNIFHeader, iNES, iNESHeader
lazy from .pokemon_mini import MiniHeader, PokemonMini
lazy from .satellaview import Satellaview, SatellaviewHeader, SatellaviewRaw, SatellaviewSWC
lazy from .snes import SNES
lazy from .virtual_boy import VirtualBoy, VirtualBoyHeader
lazy from .wii import NINTENDO_WII, WiiCISO, WiiGCZ, WiiISO, WiiNFS, WiiRVZ, WiiWAD, WiiWBFS, WiiWIA

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'FDS',
    'FDSDiskInfoHeader',
    'FDSFWNES',
    'FDSQD',
    'FDSQDTNES',
    'QDDiskInfoHeader',
    'TNESFDSHeader',
    'TNESQDDiskInfoHeader',
    'DSiEnhancedHeader',
    'DSiEnhancedSuperCardHeader',
    'DSiHeader',
    'DSiSuperCardHeader',
    'GameBoy',
    'GameBoyAdvance',
    'GameBoyColor',
    'GameCubeCISO',
    'GameCubeGCZ',
    'GameCubeISO',
    'GameCubeRVZ',
    'GameCubeWIA',
    'GBAHeader',
    'GBHeader',
    'iNES',
    'iNESHeader',
    'MiniHeader',
    'N64',
    'N64BSHeader',
    'N64ByteSwapped',
    'N64DD',
    'N64LittleEndian',
    'N64LittleEndianHeader',
    'N64Native',
    'N64NativeHeader',
    'NINTENDO_GAMECUBE',
    'NINTENDO_WII',
    'NDSHeader',
    'NDSSuperCardHeader',
    'Nintendo3DSCCI',
    'Nintendo3DSZCCI',
    'NintendoDS',
    'NintendoDSi',
    'NintendoDSiDigital',
    'NintendoDSiDigitalSuperCard',
    'NintendoDSiSuperCard',
    'NintendoDSiTAD',
    'NintendoDSSuperCard',
    'PokemonMini',
    'Satellaview',
    'SatellaviewHeader',
    'SatellaviewRaw',
    'SatellaviewSWC',
    'SNES',
    'SuperCardHeader',
    'TNES',
    'TNESHeader',
    'UNIF',
    'UNIFHeader',
    'VirtualBoy',
    'VirtualBoyHeader',
    'WiiCISO',
    'WiiGCZ',
    'WiiISO',
    'WiiNFS',
    'WiiRVZ',
    'WiiWAD',
    'WiiWBFS',
    'WiiWIA',
)
