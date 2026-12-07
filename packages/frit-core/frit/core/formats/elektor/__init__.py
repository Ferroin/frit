# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Elektor programs.'''

from typing import TYPE_CHECKING

lazy from .tvgc import TVCHeader, TVGamesComputer

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'TVGamesComputer',
    'TVCHeader',
)
