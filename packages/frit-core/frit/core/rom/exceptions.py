# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions for ROM handling code.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.types.exceptions',
    'typing',
)

from typing import TYPE_CHECKING

from ..types.exceptions import FRITException

if TYPE_CHECKING:
    from typing import Final


class ROMException(FRITException):
    '''Base class for other ROM handling exceptions.'''
    __slots__ = ()


class ROMTooSmall(ROMException):
    '''Raised when a ROM is too small for the format it is being processed as.'''
    __slots__ = ()
