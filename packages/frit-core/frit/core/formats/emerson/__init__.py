# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Emerson ROMs.'''

from typing import TYPE_CHECKING

lazy from .arcadia2001 import Arcadia2001

if TYPE_CHECKING:
    from typing import Final

__all__: Final = ('Arcadia2001',)
