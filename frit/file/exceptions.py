# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions for frit.file.'''

from __future__ import annotations

from ..types.exceptions import FRITException


class ROMFileException(FRITException):
    '''Class for exceptions rasied by ROM file handling code.'''
    __slots__ = ()
    pass
