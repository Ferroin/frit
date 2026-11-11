# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for NEC ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from .pce import PC_ENGINE, SUPERGRAFX, HuCardCopierHeader, PCEngineHeadered, PCEngineRaw, SuperGrafxHeadered, SuperGrafxRaw

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'HuCardCopierHeader',
    'PC_ENGINE',
    'PCEngineHeadered',
    'PCEngineRaw',
    'SUPERGRAFX',
    'SuperGrafxHeadered',
    'SuperGrafxRaw',
)
