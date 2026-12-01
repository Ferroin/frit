# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Mattel ROMs.'''

from typing import TYPE_CHECKING

lazy from .intellicart import CuttleCart3, CuttleCart3Header, Intellicart, IntellicartHeader
lazy from .intellivision import Intellivision

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'CuttleCart3',
    'CuttleCart3Header',
    'Intellicart',
    'IntellicartHeader',
    'Intellivision',
)
