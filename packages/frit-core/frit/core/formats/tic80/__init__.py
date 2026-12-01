# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for TIC-80 ROMs.'''

from typing import TYPE_CHECKING

lazy from .tic80 import TIC80

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'TIC80',
)
