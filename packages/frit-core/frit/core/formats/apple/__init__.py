# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Apple ROMs.'''

from typing import TYPE_CHECKING

lazy from .apple2 import (
    AppleII2IMG,
    AppleIID13,
    AppleIIDOSOrder,
    AppleIIHDV,
    AppleIIMAI,
    AppleIINIB,
    AppleIIProDOSOrder,
    AppleIISimSystemIIE,
    AppleIIWOZ,
    WOZHeader,
)
lazy from .macos import MacOSPEFExecutable, MacOSPEFHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'AppleII2IMG',
    'AppleIID13',
    'AppleIIDOSOrder',
    'AppleIIHDV',
    'AppleIIMAI',
    'AppleIINIB',
    'AppleIIProDOSOrder',
    'AppleIISimSystemIIE',
    'AppleIIWOZ',
    'MacOSPEFExecutable',
    'MacOSPEFHeader',
    'WOZHeader',
)
