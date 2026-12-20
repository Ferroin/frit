# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Amstrad ROMs.'''

from typing import TYPE_CHECKING

lazy from .cpc import CPCCSW, CPCDSK, CPCMFM, CPCTD0, CPCDSKHeader, CPCExtendedDSK, CPCExtendedDSKHeader, CPCMFMHeader, CPCTD0Header
lazy from .gx4000 import GX4000CPR, CPRCartridgeImage, CPRHeader, CPRLayout, bank_number, read_cpr

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'CPCCSW',
    'CPCDSK',
    'CPCDSKHeader',
    'CPCExtendedDSK',
    'CPCExtendedDSKHeader',
    'CPCMFM',
    'CPCMFMHeader',
    'CPCTD0',
    'CPCTD0Header',
    'CPRCartridgeImage',
    'CPRHeader',
    'CPRLayout',
    'GX4000CPR',
    'bank_number',
    'read_cpr',
)
