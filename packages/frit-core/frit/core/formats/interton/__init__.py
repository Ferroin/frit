# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Interton ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = ('typing',)

from typing import TYPE_CHECKING

from .vc4000 import VC4000

if TYPE_CHECKING:
    from typing import Final

__all__: Final = ('VC4000',)
