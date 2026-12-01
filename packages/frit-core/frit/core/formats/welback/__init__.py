# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Welback ROMs.'''

from typing import TYPE_CHECKING

lazy from .megaduck import MegaDuck

if TYPE_CHECKING:
    from typing import Final

__all__: Final = ('MegaDuck',)
