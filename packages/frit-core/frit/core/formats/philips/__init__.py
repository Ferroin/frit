# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Philips ROMs.'''

from typing import TYPE_CHECKING

lazy from .cdi import CD_I, CDiCCD, CDiCHD, CDiCUE, CDiDisc, CDiMDS, CDiNRG, CDiTOC

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'CD_I',
    'CDiCCD',
    'CDiCHD',
    'CDiCUE',
    'CDiDisc',
    'CDiMDS',
    'CDiNRG',
    'CDiTOC',
)
