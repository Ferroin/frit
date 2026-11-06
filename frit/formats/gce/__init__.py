# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for GCE ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from .vectrex import Vectrex, VectrexHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'Vectrex',
    'VectrexHeader',
)
