# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions for ROM handling code.'''

from __future__ import annotations

from ..types.exceptions import PyRMTKException


class ROMException(PyRMTKException):
    '''Base class for other ROM handling exceptions.'''


class ROMTooSmall(ROMException):
    '''Raised when a ROM is too small for the format it is being processed as.'''


class SoftPatchFailed(ROMException):
    '''Raised when softpatching a ROM failed.'''
