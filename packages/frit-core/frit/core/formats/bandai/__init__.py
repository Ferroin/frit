# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Bandai ROMs.'''

from typing import TYPE_CHECKING

lazy from .sufami_turbo import SUFAMI_TURBO, SufamiTurboCopierHeader, SufamiTurboHeader, SufamiTurboHeadered, SufamiTurboRaw
lazy from .wonderswan import WonderSwan, WonderSwanColor, WonderSwanHeader, WonderSwanWSR, WSRHeader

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
    'WSRHeader',
    'WonderSwanWSR',
)
