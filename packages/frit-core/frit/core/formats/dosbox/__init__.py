# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for DOSBox packages.'''

from typing import TYPE_CHECKING

lazy from .pure import DOSC, DOSZ

if TYPE_CHECKING:
    from typing import Final

__all__: Final = ('DOSC', 'DOSZ')
