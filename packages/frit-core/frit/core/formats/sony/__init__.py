# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Sony ROMs.'''

from typing import TYPE_CHECKING

lazy from .ps1 import PLAYSTATION, PlayStationCCD, PlayStationCHD, PlayStationCUE, PlayStationDisc, PlayStationISO, PlayStationMDS, PlayStationPBP
lazy from .ps2 import (
    PLAYSTATION_2,
    PlayStation2CCD,
    PlayStation2CHD,
    PlayStation2CHDCD,
    PlayStation2CUE,
    PlayStation2Disc,
    PlayStation2ISO,
    PlayStation2MDS,
)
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
    'PlayStation2CCD',
    'PlayStation2MDS',
    'PlayStation2Disc',
    'PlayStation2ISO',
    'PlayStationCHD',
    'PlayStationCUE',
    'PlayStationCCD',
    'PlayStationMDS',
    'PlayStationDisc',
    'PlayStationISO',
    'PlayStationPBP',
)
