# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Sega ROMs.'''

from typing import TYPE_CHECKING

from .dreamcast import (
    DREAMCAST,
    MIL_CD,
    MILCDCCD,
    MILCDCDI,
    MILCDCHD,
    MILCDCUE,
    MILCDISO,
    MILCDMDS,
    MILCDNRG,
    MILCDTOC,
    DreamcastCDI,
    DreamcastCHD,
    DreamcastCUE,
    DreamcastDisc,
    DreamcastGDI,
    DreamcastTOC,
    MILCDDisc,
)
from .mcd import MEGA_CD, MegaCDCCD, MegaCDCHD, MegaCDCUE, MegaCDDisc, MegaCDISO, MegaCDMDS, MegaCDNRG, MegaCDRaw, MegaCDTOC
from .md import MCDBoot, MDHeader, MegaDrive, Pico, Sega32X, TeraDrive, TeraDrive68k, TeraDrivex86, TMSSBoot
from .saturn import SATURN, SaturnCCD, SaturnCHD, SaturnCUE, SaturnDisc, SaturnISO, SaturnMDS, SaturnNRG, SaturnTOC
from .sg1k import SG1000
from .sms import SMS, CodemastersHeader, GameGear, SDSCHeader, SMSHeader, SMSLegacy, SMSModern

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'CodemastersHeader',
    'DREAMCAST',
    'DreamcastCDI',
    'DreamcastCHD',
    'DreamcastCUE',
    'DreamcastTOC',
    'DreamcastDisc',
    'DreamcastGDI',
    'GameGear',
    'MCDBoot',
    'MDHeader',
    'MEGA_CD',
    'MILCDCDI',
    'MILCDCHD',
    'MILCDCUE',
    'MILCDTOC',
    'MILCDCCD',
    'MILCDMDS',
    'MILCDNRG',
    'MILCDDisc',
    'MILCDISO',
    'MIL_CD',
    'MegaCDCHD',
    'MegaCDCUE',
    'MegaCDTOC',
    'MegaCDCCD',
    'MegaCDMDS',
    'MegaCDNRG',
    'MegaCDDisc',
    'MegaCDRaw',
    'MegaCDISO',
    'MegaDrive',
    'Pico',
    'SATURN',
    'SDSCHeader',
    'SMS',
    'Sega32X',
    'SG1000',
    'SaturnCHD',
    'SaturnCUE',
    'SaturnTOC',
    'SaturnCCD',
    'SaturnMDS',
    'SaturnNRG',
    'SaturnDisc',
    'SaturnISO',
    'SMSHeader',
    'SMSLegacy',
    'SMSModern',
    'TeraDrive',
    'TeraDrive68k',
    'TeraDrivex86',
    'TMSSBoot',
)
