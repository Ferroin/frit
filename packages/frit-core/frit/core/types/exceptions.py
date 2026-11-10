# Copyright (c) 2023-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exception types for frit.'''

from __future__ import annotations


class FRITException(Exception):
    '''Base exception type for all exceptions raised by frit code.'''
    __slots__ = ()


class InvalidPath(FRITException):
    '''Raised when trying to open an invalid path.'''
    __slots__ = ()


class SoftPatchFailed(FRITException):
    '''Raised when softpatching a file failed.'''
    __slots__ = ()
