# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Sony ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from .ps1 import PLAYSTATION, PlayStationCHD, PlayStationCUE, PlayStationDisc, PlayStationISO
from .ps2 import PLAYSTATION_2, PlayStation2CHD, PlayStation2CHDCD, PlayStation2CUE, PlayStation2Disc, PlayStation2ISO
from .psp import PLAYSTATION_PORTABLE, PSPCHD, PSPCHDCD, PSPISO, PSPDisc

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'PLAYSTATION',
    'PLAYSTATION_2',
    'PLAYSTATION_PORTABLE',
    'PSPCHD',
    'PSPCHDCD',
    'PSPDisc',
    'PSPISO',
    'PlayStation2CHD',
    'PlayStation2CHDCD',
    'PlayStation2CUE',
    'PlayStation2Disc',
    'PlayStation2ISO',
    'PlayStationCHD',
    'PlayStationCUE',
    'PlayStationDisc',
    'PlayStationISO',
)
