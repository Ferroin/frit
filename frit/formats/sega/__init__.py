# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Sega ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from .md import MCDBoot, MDHeader, MegaDrive, Pico, Sega32X, TeraDrive, TeraDrive68k, TeraDrivex86, TMSSBoot
from .sg1k import SG1000
from .sms import CodemastersHeader, GameGear, MasterSystem, SDSCHeader, SMSHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'CodemastersHeader',
    'GameGear',
    'MasterSystem',
    'MCDBoot',
    'MDHeader',
    'MegaDrive',
    'Pico',
    'SDSCHeader',
    'Sega32X',
    'SG1000',
    'SMSHeader',
    'TeraDrive',
    'TeraDrive68k',
    'TeraDrivex86',
    'TMSSBoot',
)
