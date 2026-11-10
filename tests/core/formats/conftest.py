# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared typed header doubles for isolated format parser and validator tests.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.types.frozen',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING, Final, Protocol, Self

import pytest

from frit.core.rom.header.core import FixedHeader
from frit.core.rom.header.data import HeaderData
from frit.core.rom.header.fields import HeaderFields, ImmutableHeaderFieldMap
from frit.core.types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Mapping

    from frit.core.types.info import InfoProp


class HeaderFactory(Protocol):
    __slots__ = ()

    def __call__(self: Self, fields: ImmutableHeaderFieldMap, /, *, raw: bytes = b'', offset: int = 0,
                 data: Mapping[str, InfoProp] = frozendict()) -> FixedHeader: ...


class _ParsedHeader(FixedHeader, base=True, fields=()):
    '''Hold independently specified fields and metadata without running a format parser.'''
    __slots__ = ('__values',)

    def __init__(self: Self, fields: ImmutableHeaderFieldMap, /, *, raw: bytes, offset: int, data: Mapping[str, InfoProp]) -> None:
        self._fields = HeaderFields(fields)
        self._raw = raw
        self._offset = offset
        self.__values = frozendict({name: HeaderData(value=value, valid=None) for name, value in data.items()})

    def __getitem__(self: Self, key: str) -> HeaderData:
        return self.__values[key]


@pytest.fixture
def header_factory() -> HeaderFactory:
    '''Supply parsed fields without invoking the parser under test to build expectations.'''
    def make_header(fields: ImmutableHeaderFieldMap, /, *, raw: bytes = b'', offset: int = 0,
                    data: Mapping[str, InfoProp] = frozendict()) -> FixedHeader:
        return _ParsedHeader(fields, raw=raw, offset=offset, data=data)

    return make_header
