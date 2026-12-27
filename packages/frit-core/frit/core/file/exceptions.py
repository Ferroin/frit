# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions for frit.core.file.'''


from ..types.exceptions import FRITException


class ROMFileException(FRITException):
    '''Class for exceptions raised by ROM file handling code.'''
    __slots__ = ()


class ContainerError(ROMFileException, OSError):
    '''Raised when the library that reads or writes a container reports an error, such as for a damaged archive.

       The error reported by the library is the `__cause__` of this one.'''
