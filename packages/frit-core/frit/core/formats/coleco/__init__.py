# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Coleco ROMs.'''

from typing import TYPE_CHECKING

lazy from .colecovision import ColecoVision, ColecoVisionHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'ColecoVision',
    'ColecoVisionHeader',
)
