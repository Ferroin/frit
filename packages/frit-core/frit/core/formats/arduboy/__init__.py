# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Arduboy ROMs.'''

from typing import TYPE_CHECKING

from .arduboy import ARDUBOY, ARDUBOY_FX
from .flashcart import ArduboyFXFlashCart, ArduboyFXFlashCartHeader
from .hex import ArduboyFXHex, ArduboyHex
from .package import ArduboyFXPackage, ArduboyPackage, ArduboyPackageHeader, RAArduboyPackageMD5

if TYPE_CHECKING:
    from typing import Final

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
