# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Sony ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from .ps1 import PLAYSTATION, PlayStationCHD, PlayStationCUE, PlayStationDisc, PlayStationISO

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'PLAYSTATION',
    'PlayStationCHD',
    'PlayStationCUE',
    'PlayStationDisc',
    'PlayStationISO',
)
