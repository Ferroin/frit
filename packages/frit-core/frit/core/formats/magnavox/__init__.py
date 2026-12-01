# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Magnavox ROMs.'''

from typing import TYPE_CHECKING

lazy from .odyssey2 import Odyssey2

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'Odyssey2',
)
