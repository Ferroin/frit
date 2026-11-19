# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Nintendo ROMs.'''

from typing import TYPE_CHECKING

from .ds import (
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
    NintendoDSSuperCard,
    SuperCardHeader,
)
from .fds import FDS, FDSFWNES, FDSQD, FDSQDTNES, FDSDiskInfoHeader, QDDiskInfoHeader, TNESFDSHeader, TNESQDDiskInfoHeader
from .gameboy import GameBoy, GameBoyColor, GBHeader
from .gamecube import NINTENDO_GAMECUBE, GameCubeCISO, GameCubeGCZ, GameCubeISO, GameCubeRVZ, GameCubeWIA
from .gba import GameBoyAdvance, GBAHeader
from .n64 import N64, N64DD, N64BSHeader, N64ByteSwapped, N64LittleEndian, N64LittleEndianHeader, N64Native, N64NativeHeader
from .nes import TNES, UNIF, TNESHeader, UNIFHeader, iNES, iNESHeader
from .pokemon_mini import MiniHeader, PokemonMini
from .satellaview import Satellaview, SatellaviewHeader, SatellaviewRaw, SatellaviewSWC
from .snes import SNES
from .virtual_boy import VirtualBoy, VirtualBoyHeader
from .wii import NINTENDO_WII, WiiCISO, WiiGCZ, WiiISO, WiiNFS, WiiRVZ, WiiWAD, WiiWBFS, WiiWIA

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
    'NintendoDS',
    'NintendoDSi',
    'NintendoDSiDigital',
    'NintendoDSiDigitalSuperCard',
    'NintendoDSiSuperCard',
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
