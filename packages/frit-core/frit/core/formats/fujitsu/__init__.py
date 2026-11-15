# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Fujitsu ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from .fmtowns import FMTownsD88, FMTownsHDM

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'FMTownsD88',
    'FMTownsHDM',
)
