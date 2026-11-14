# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Bandai ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from .sufami_turbo import SUFAMI_TURBO, SufamiTurboCopierHeader, SufamiTurboHeader, SufamiTurboHeadered, SufamiTurboRaw
from .wonderswan import WonderSwan, WonderSwanColor, WonderSwanHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'SUFAMI_TURBO',
    'SufamiTurboCopierHeader',
    'SufamiTurboHeader',
    'SufamiTurboHeadered',
    'SufamiTurboRaw',
    'WonderSwan',
    'WonderSwanColor',
    'WonderSwanHeader',
)
