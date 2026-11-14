# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format classes for file formats shared by ROM formats for several platforms.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from .disc import GenericCHD, GenericCUE, GenericISO9660, GenericUDF

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'GenericCHD',
    'GenericCUE',
    'GenericISO9660',
    'GenericUDF',
)
