# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Sony ROMs.'''

from typing import TYPE_CHECKING

lazy from .ps1 import (
    PLAYSTATION,
    PlayStationCBN,
    PlayStationCCD,
    PlayStationCHD,
    PlayStationCUE,
    PlayStationDisc,
    PlayStationECM,
    PlayStationISO,
    PlayStationMDS,
    PlayStationNRG,
    PlayStationPBP,
    PlayStationPSF,
    PlayStationRaw,
    PlayStationTOC,
    PSF1Header,
)
lazy from .ps2 import (
    PLAYSTATION_2,
    PlayStation2BDV2,
    PlayStation2CCD,
    PlayStation2CHD,
    PlayStation2CHDCD,
    PlayStation2CSO,
    PlayStation2CUE,
    PlayStation2Disc,
    PlayStation2ELF,
    PlayStation2ELFHeader,
    PlayStation2ISO,
    PlayStation2MDS,
    PlayStation2NRG,
    PlayStation2Raw2336,
    PlayStation2Raw2352,
    PlayStation2Raw2448,
    PlayStation2TOC,
    PlayStation2ZSO,
)
lazy from .psp import PLAYSTATION_PORTABLE, PSPCHD, PSPCHDCD, PSPCSO, PSPISO, PSPNPDRM, PSPPBP, PSPZSO, PSPDisc, PSPEbootPBP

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
    'PSPZSO',
    'PlayStation2BDV2',
    'PlayStation2CHD',
    'PlayStation2CHDCD',
    'PlayStation2CSO',
    'PlayStation2CUE',
    'PlayStation2TOC',
    'PlayStation2CCD',
    'PlayStation2MDS',
    'PlayStation2NRG',
    'PlayStation2Raw2336',
    'PlayStation2Raw2352',
    'PlayStation2Raw2448',
    'PlayStation2Disc',
    'PlayStation2ISO',
    'PlayStation2ZSO',
    'PlayStationCBN',
    'PlayStationCHD',
    'PlayStationCUE',
    'PlayStationTOC',
    'PlayStationCCD',
    'PlayStationMDS',
    'PlayStationNRG',
    'PlayStationDisc',
    'PlayStationECM',
    'PlayStationISO',
    'PlayStationPBP',
    'PlayStationRaw',
    'PSF1Header',
    'PlayStationPSF',
    'PlayStation2ELFHeader',
    'PlayStation2ELF',
)
