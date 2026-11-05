# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions related to header handling in frit'''

from __future__ import annotations

from ...types.format import InvalidFormat


class BadHeader(InvalidFormat):
    '''Raised to indicate that an invalid ROM header was encountered.'''
    __slots__ = ()
    pass
