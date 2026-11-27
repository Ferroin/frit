# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions related to header handling in frit'''


from typing import Self

from ...types.format import InvalidFormat


class BadHeader(InvalidFormat):
    '''Raised to indicate that an invalid ROM header was encountered.'''
    __slots__ = ()
    pass


class HeaderValidationError(BadHeader):
    '''A required header field failed validation.'''

    __slots__ = ('header', 'field', 'detail')

    def __init__(self: Self, header: str, field: str, detail: str) -> None:
        self.header = header
        self.field = field
        self.detail = detail
        super().__init__(header, field, detail)

    def __str__(self: Self) -> str:
        return f'{self.header}: Validation of {self.field} failed: {self.detail}'
