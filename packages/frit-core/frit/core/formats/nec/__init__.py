# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for NEC ROMs.'''

from typing import TYPE_CHECKING

lazy from .pc88 import PC88D88
lazy from .pce import (
    PC_ENGINE,
    SUPERGRAFX,
    HESHeader,
    HuCardCopierHeader,
    PCEngineHeadered,
    PCEngineHES,
    PCEngineRaw,
    SuperGrafxHeadered,
    SuperGrafxRaw,
)
lazy from .pcecd import CD_ROM2, CDROM2CCD, CDROM2CHD, CDROM2CUE, CDROM2MDS, CDROM2NRG, CDROM2TOC, CDROM2Disc
lazy from .pcfx import PCFXCCD, PCFXCHD, PCFXCUE, PCFXMDS, PCFXNRG, PCFXTOC, PCFXDisc

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'PCFXCCD',
    'PCFXCHD',
    'PCFXCUE',
    'PCFXDisc',
    'PCFXMDS',
    'PCFXNRG',
    'PCFXTOC',
    'CD_ROM2',
    'CDROM2CHD',
    'CDROM2CUE',
    'CDROM2TOC',
    'CDROM2CCD',
    'CDROM2MDS',
    'CDROM2NRG',
    'CDROM2Disc',
    'HuCardCopierHeader',
    'PC88D88',
    'PC_ENGINE',
    'PCEngineHeadered',
    'PCEngineRaw',
    'SUPERGRAFX',
    'SuperGrafxHeadered',
    'SuperGrafxRaw',
    'HESHeader',
    'PCEngineHES',
)
