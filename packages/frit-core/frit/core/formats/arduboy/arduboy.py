# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Compound formats for Arduboy games, combining the formats of the Arduboy ROM format modules.

   All Arduboy formats are provided by one plugin, which registers the formats listed in `FORMATS` here.'''

from typing import TYPE_CHECKING

from .flashcart import ArduboyFXFlashCart
from .hex import ArduboyFXHex, ArduboyHex
from .package import ArduboyFXPackage, ArduboyPackage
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


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    ArduboyFXFlashCart,
    ArduboyHex,
    ArduboyFXHex,
    ArduboyPackage,
    ArduboyFXPackage,
    ARDUBOY,
    ARDUBOY_FX,
)

__all__: Final = (
    'ARDUBOY',
    'ARDUBOY_FX',
)
