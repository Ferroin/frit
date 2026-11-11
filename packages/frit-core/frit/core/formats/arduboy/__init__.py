# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Arduboy ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.base',
    'typing',
)

from typing import TYPE_CHECKING

from .flashcart import ArduboyFXFlashCart, ArduboyFXFlashCartHeader
from .hex import ArduboyFXHex, ArduboyHex
from .package import ArduboyFXPackage, ArduboyPackage, ArduboyPackageHeader, RAArduboyPackageMD5
from ...rom.base import CompoundROMFormat

if TYPE_CHECKING:
    from typing import Final

ARDUBOY: Final = CompoundROMFormat(
    name='Arduboy Game',
    id='arduboy-arduboy',
    aliases=frozenset({
        'arduboy',
    }),
    platform=ArduboyHex.META.platform,
    formats=(
        ArduboyHex,
        ArduboyPackage,
    ),
)

ARDUBOY_FX: Final = CompoundROMFormat(
    name='Arduboy FX Game',
    id='arduboy-arduboy-fx',
    aliases=frozenset({
        'arduboy-fx',
    }),
    platform=ArduboyFXHex.META.platform,
    formats=(
        ArduboyFXHex,
        ArduboyFXPackage,
        ArduboyFXFlashCart,
    ),
)

__all__: Final = (
    'ARDUBOY',
    'ARDUBOY_FX',
    'ArduboyFXFlashCart',
    'ArduboyFXFlashCartHeader',
    'ArduboyFXHex',
    'ArduboyFXPackage',
    'ArduboyHex',
    'ArduboyPackage',
    'ArduboyPackageHeader',
    'RAArduboyPackageMD5',
)
