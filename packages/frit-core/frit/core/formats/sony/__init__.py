# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Sony ROMs.'''

from typing import TYPE_CHECKING

lazy from .ps1 import PLAYSTATION, PlayStationCHD, PlayStationCUE, PlayStationDisc, PlayStationISO, PlayStationPBP
lazy from .ps2 import PLAYSTATION_2, PlayStation2CHD, PlayStation2CHDCD, PlayStation2CUE, PlayStation2Disc, PlayStation2ISO
lazy from .psp import PLAYSTATION_PORTABLE, PSPCHD, PSPCHDCD, PSPCSO, PSPISO, PSPNPDRM, PSPPBP, PSPDisc, PSPEbootPBP

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'PLAYSTATION',
    'PLAYSTATION_2',
    'PLAYSTATION_PORTABLE',
    'PSPCHD',
    'PSPCHDCD',
    'PSPCSO',
    'PSPDisc',
    'PSPEbootPBP',
    'PSPISO',
    'PSPNPDRM',
    'PSPPBP',
    'PlayStation2CHD',
    'PlayStation2CHDCD',
    'PlayStation2CUE',
    'PlayStation2Disc',
    'PlayStation2ISO',
    'PlayStationCHD',
    'PlayStationCUE',
    'PlayStationDisc',
    'PlayStationISO',
    'PlayStationPBP',
)
