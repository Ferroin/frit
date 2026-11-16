# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions for frit.dat.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.types.exceptions',
    'typing',
)

from typing import TYPE_CHECKING

from frit.core.types.exceptions import FRITException

if TYPE_CHECKING:
    from typing import Final


class MissingDependency(FRITException):
    '''Raised when loading a ROM database requires an optional dependency that is not installed.'''
    __slots__ = ()


__all__: Final = (
    'MissingDependency',
)
