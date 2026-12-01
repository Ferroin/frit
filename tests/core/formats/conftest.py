# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared typed header doubles for isolated format parser and validator tests.'''

from typing import TYPE_CHECKING, Protocol, Self

import pytest

from frit.core.rom.header.core import FixedHeader
lazy from frit.core.rom.header.data import HeaderData
lazy from frit.core.rom.header.fields import HeaderFields, ImmutableHeaderFieldMap

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from frit.core.types.file import ROBinary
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

    def _parse_file_once[T](self: Self, file: ROBinary, parser: Callable[[ROBinary], T], /) -> T:
        # This test double has no backing stream.
        return parser(file)

    def __getitem__(self: Self, key: str) -> HeaderData:
        return self.__values[key]


@pytest.fixture
def header_factory() -> HeaderFactory:
    '''Supply parsed fields without invoking the parser under test to build expectations.'''
    def make_header(fields: ImmutableHeaderFieldMap, /, *, raw: bytes = b'', offset: int = 0,
                    data: Mapping[str, InfoProp] = frozendict()) -> FixedHeader:
        return _ParsedHeader(fields, raw=raw, offset=offset, data=data)

    return make_header
