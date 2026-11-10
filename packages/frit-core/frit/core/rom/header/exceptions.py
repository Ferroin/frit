# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions related to header handling in frit'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.types.format',
    'typing',
)

from typing import TYPE_CHECKING

from ...types.format import InvalidFormat

if TYPE_CHECKING:
    from typing import Final


class BadHeader(InvalidFormat):
    '''Raised to indicate that an invalid ROM header was encountered.'''
    __slots__ = ()
    pass
