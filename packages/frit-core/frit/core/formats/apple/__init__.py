# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Apple ROMs.'''

from typing import TYPE_CHECKING

lazy from .apple2 import AppleIID13, AppleIIDOSOrder, AppleIINIB, AppleIIProDOSOrder, AppleIIWOZ, WOZHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'AppleIID13',
    'AppleIIDOSOrder',
    'AppleIINIB',
    'AppleIIProDOSOrder',
    'AppleIIWOZ',
    'WOZHeader',
)
