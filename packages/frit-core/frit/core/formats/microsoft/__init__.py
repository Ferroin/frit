# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Microsoft ROMs.'''

from typing import TYPE_CHECKING

lazy from .dos import DOSMZExecutable, DOSMZHeader
lazy from .msx import MSXCartridge, MSXCartridgeHeader, MSXCassette, MSXCassetteHeader, MSXDisk, MSXHardDisk
lazy from .windows import (
    WindowsLEExecutable,
    WindowsLEHeader,
    WindowsLXExecutable,
    WindowsLXHeader,
    WindowsNEExecutable,
    WindowsNEHeader,
    WindowsPE32PlusExecutable,
    WindowsPE32PlusHeader,
    WindowsPEExecutable,
    WindowsPEHeader,
)
lazy from .xbox import MICROSOFT_XBOX, XboxCCI, XboxDisc, XboxISO, XboxXISO

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'DOSMZExecutable',
    'DOSMZHeader',
    'MICROSOFT_XBOX',
    'MSXCartridge',
    'MSXCartridgeHeader',
    'MSXCassette',
    'MSXCassetteHeader',
    'MSXDisk',
    'MSXHardDisk',
    'WindowsLEExecutable',
    'WindowsLEHeader',
    'WindowsLXExecutable',
    'WindowsLXHeader',
    'WindowsNEExecutable',
    'WindowsNEHeader',
    'WindowsPE32PlusExecutable',
    'WindowsPE32PlusHeader',
    'WindowsPEExecutable',
    'WindowsPEHeader',
    'XboxCCI',
    'XboxDisc',
    'XboxISO',
    'XboxXISO',
)
