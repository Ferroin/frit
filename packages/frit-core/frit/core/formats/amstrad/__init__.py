# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Amstrad ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from .cpc import CPCDSK, CPCDSKHeader, CPCExtendedDSK, CPCExtendedDSKHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'CPCDSK',
    'CPCDSKHeader',
    'CPCExtendedDSK',
    'CPCExtendedDSKHeader',
)
