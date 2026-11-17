# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions for frit.core.file.'''


from ..types.exceptions import FRITException


class ROMFileException(FRITException):
    '''Class for exceptions raised by ROM file handling code.'''
    __slots__ = ()
    pass
