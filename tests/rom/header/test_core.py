# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.rom.header.core'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.rom.header.core',
    'frit.rom.header.data',
    'frit.rom.header.exceptions',
    'frit.rom.header.fields',
    'io',
    'pytest',
    're',
    'typing',
)

import re

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.rom.header.core import FixedHeader, VariableHeader
from frit.rom.header.data import HeaderDataMeta, parse_direct
from frit.rom.header.exceptions import BadHeader
from frit.rom.header.fields import FieldType, HeaderFieldMeta

if TYPE_CHECKING:
    from typing import Final


class _FixedBCDHeader(
    FixedHeader,
    name='Test fixed BCD header',
    regex=re.compile(rb'..', re.DOTALL),
    fields=(HeaderFieldMeta(name='Value', type=FieldType.PACKED_BCD, extra=4),),
    data=(HeaderDataMeta(name='Value', parser=parse_direct(int, 'Value')),),
):
    '''Fixed header whose regex does not constrain its packed BCD field.'''
    __slots__ = ()


class _VariableBCDHeader(
    VariableHeader,
    name='Test variable BCD header',
    regex=re.compile(rb'(..)', re.DOTALL),
    min_offset=0,
    min_size=2,
    max_size=2,
    fields=(HeaderFieldMeta(name='Value', type=FieldType.PACKED_BCD, extra=4),),
    data=(HeaderDataMeta(name='Value', parser=parse_direct(int, 'Value')),),
):
    '''Variable header whose regex does not constrain its packed BCD field.'''
    __slots__ = ()


@pytest.mark.parametrize('header', (_FixedBCDHeader, _VariableBCDHeader))
def test_undecodable_fields(header: type[FixedHeader | VariableHeader]) -> None:
    '''Fields that cannot be decoded MUST raise BadHeader.'''
    with pytest.raises(BadHeader):
        header(BytesIO(b'\xff\xff'))


@pytest.mark.parametrize('header', (_FixedBCDHeader, _VariableBCDHeader))
def test_decodable_fields(header: type[FixedHeader | VariableHeader]) -> None:
    '''Valid packed BCD fields MUST still decode.'''
    assert header(BytesIO(b'\x12\x34')).fields['Value'] == 1234
