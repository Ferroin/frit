# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format handling for frit.

   Most users will want to use the REGISTRY object to do format lookups
   instead of directly interacting with the format modules themselves.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.registry',
    'typing',
)

from typing import TYPE_CHECKING

from . import (amstrad, apple, arduboy, atari, bandai, coleco, elektor, emerson, fairchild, fallback, fujitsu, gce, interton, magnavox,
               mattel, media, microsoft, nec, nintendo, pico8, sega, snk, sony, threedo, tic80, uzebox, wasm4, watara, welback)
from ..registry import FORMAT_REGISTRY as REGISTRY

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'REGISTRY',
    'amstrad',
    'apple',
    'arduboy',
    'atari',
    'bandai',
    'coleco',
    'elektor',
    'emerson',
    'fairchild',
    'fallback',
    'fujitsu',
    'gce',
    'interton',
    'magnavox',
    'mattel',
    'media',
    'microsoft',
    'nec',
    'nintendo',
    'pico8',
    'sega',
    'snk',
    'sony',
    'threedo',
    'tic80',
    'uzebox',
    'wasm4',
    'watara',
    'welback',
)
