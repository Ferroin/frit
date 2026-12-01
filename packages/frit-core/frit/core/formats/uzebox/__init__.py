# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Uzebox ROMs.'''

from typing import TYPE_CHECKING

lazy from .uzebox import Uzebox, UzeboxHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'Uzebox',
    'UzeboxHeader',
)
