# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Nintendo ROMs.'''

from __future__ import annotations

from typing import Final

from .gameboy import GameBoy, GameBoyAdvance, GameBoyColor, GBAHeader, GBHeader
from .pokemon_mini import MiniHeader, PokemonMini

_formats: Final = frozenset({
    GameBoy,
    GameBoyAdvance,
    GameBoyColor,
    PokemonMini,
})

__all__ = (
    'GameBoy',
    'GameBoyAdvance',
    'GameBoyColor',
    'GBAHeader',
    'GBHeader',
    'MiniHeader',
    'PokemonMini',
)
