# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.header.core'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.exceptions',
    'frit.core.rom.header.fields',
    'io',
    'pytest',
    're',
    'typing',
)

import re

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.rom.header.core import FixedHeader, VariableHeader
from frit.core.rom.header.data import HeaderDataMeta, parse_direct, validate_magic_number, validate_via_header_regex
from frit.core.rom.header.exceptions import BadHeader
from frit.core.rom.header.fields import FieldType, HeaderFieldMeta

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


class _RetryHeader(
    FixedHeader,
    name='Test retried fixed header',
    regex=re.compile(rb'..', re.DOTALL),
    offset=(0, 2, 4),
    fields=(
        HeaderFieldMeta(name='Value', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=1),
    ),
    data=(
        HeaderDataMeta(name='Value', parser=parse_direct(int, 'Value'), validator=validate_via_header_regex, must_validate=True),
        HeaderDataMeta(name='Magic', parser=parse_direct(int, 'Magic'), validator=validate_magic_number(0x5a, int), must_validate=True),
    ),
):
    '''Fixed header tried at several offsets, whose second data item only validates at the right offset.'''
    __slots__ = ()


def test_offset_retry_discards_failed_values() -> None:
    '''Values validated at a failed offset MUST NOT be reused for the offset that succeeds.'''
    header = _RetryHeader(BytesIO(b'\x01\x00\x02\x5a\x03\x00'))
    assert header.offset == 0x2
    assert header['Value'].value == 2
    assert header.raw == b'\x02\x5a'


def test_offset_retry_all_failed() -> None:
    '''A header whose every offset fails validation MUST be rejected.'''
    with pytest.raises(BadHeader):
        _RetryHeader(BytesIO(b'\x01\x00\x02\x00\x03\x00'))
