# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions for frit.core.file.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.types.exceptions',
    'typing',
)

from typing import TYPE_CHECKING

from ..types.exceptions import FRITException

if TYPE_CHECKING:
    from typing import Final


class ROMFileException(FRITException):
    '''Class for exceptions raised by ROM file handling code.'''
    __slots__ = ()
    pass
