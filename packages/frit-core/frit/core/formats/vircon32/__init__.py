# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for Vircon32.'''

from typing import TYPE_CHECKING

lazy from .vircon32 import Vircon32, Vircon32Header

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'Vircon32Header',
    'Vircon32',
)
