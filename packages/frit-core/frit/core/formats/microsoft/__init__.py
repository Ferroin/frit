# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Microsoft ROMs.'''

from typing import TYPE_CHECKING

lazy from .msx import MSXCartridge, MSXCartridgeHeader, MSXCassette, MSXCassetteHeader, MSXDisk, MSXHardDisk
lazy from .xbox import MICROSOFT_XBOX, XboxCCI, XboxDisc, XboxISO, XboxXISO

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'MICROSOFT_XBOX',
    'MSXCartridge',
    'MSXCartridgeHeader',
    'MSXCassette',
    'MSXCassetteHeader',
    'MSXDisk',
    'MSXHardDisk',
    'XboxCCI',
    'XboxDisc',
    'XboxISO',
    'XboxXISO',
)
