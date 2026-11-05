# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions for ROM handling code.'''

from __future__ import annotations

from ..types.exceptions import FRITException


class ROMException(FRITException):
    '''Base class for other ROM handling exceptions.'''
    __slots__ = ()


class ROMTooSmall(ROMException):
    '''Raised when a ROM is too small for the format it is being processed as.'''
    __slots__ = ()
