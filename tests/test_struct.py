# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.struct'''

from __future__ import annotations

import random

from dataclasses import dataclass
from itertools import product
from typing import TYPE_CHECKING

import pytest

from frit.struct import (CompoundData, CompoundField, CompoundFieldType, Field, FieldType, Structure, _pack_beats_integer, _pack_compound,
                         _pack_fixed_string, _pack_float, _pack_integer, _pack_packed_bcd, _pack_pascal_string, _pack_signed_integer,
                         _pack_variable_string, _unpack_beats_integer, _unpack_compound, _unpack_fixed_string, _unpack_float, _unpack_integer,
                         _unpack_packed_bcd, _unpack_pascal_string, _unpack_signed_integer, _unpack_variable_string, byte_order_transform)

if TYPE_CHECKING:
    from typing import Final


@dataclass(kw_only=True, frozen=True, slots=True)
class Sample[T]:
    field: Field
    value: T
    data: bytes
    size: int


TRANSFORM_CASES: Final = (
    (b'abcd', (0, 1, 2, 3), b'abcd'),
    (b'abcd', (3, 2, 1, 0), b'dcba'),
    (b'abcd', (1, 0, 3, 2), b'badc'),
    (b'abcd', (1, 0), b'badc'),
    (b'abcdef', (2, 0, 1), b'cabfde'),
)

INTEGER_CASES: Final = (
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=1,
            little_endian=False,
        ),
        size=1,
        data=b'\x00',
        value=0,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=1,
            little_endian=False,
        ),
        size=1,
        data=b'\x55',
        value=0x55,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=1,
            little_endian=True,
        ),
        size=1,
        data=b'\x55',
        value=0x55,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        size=2,
        data=b'\x80\x00',
        value=0x8000,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        size=2,
        data=b'\x80\x00',
        value=0x0080,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=3,
            little_endian=False,
        ),
        size=3,
        data=b'\x80\x00\x55',
        value=0x800055,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=3,
            little_endian=True,
        ),
        size=3,
        data=b'\x80\x00\x55',
        value=0x550080,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=1,
            little_endian=False,
        ),
        size=1,
        data=b'\x00\x01',
        value=0,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=1,
            little_endian=False,
        ),
        size=1,
        data=b'\x55\x00',
        value=0x55,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=1,
            little_endian=True,
        ),
        size=1,
        data=b'\x55\x00',
        value=0x55,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        size=2,
        data=b'\x80\x00\x00',
        value=0x8000,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        size=2,
        data=b'\x80\x00\x00',
        value=0x0080,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=3,
            little_endian=False,
        ),
        size=3,
        data=b'\x80\x00\x55\x00',
        value=0x800055,
    ),
    Sample(
        field=Field(
            type=FieldType.INTEGER,
            size=3,
            little_endian=True,
        ),
        size=3,
        data=b'\x80\x00\x55\x00',
        value=0x550080,
    ),
)

SIGNED_INTEGER_CASES: Final = (
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=1,
            little_endian=False,
        ),
        size=1,
        data=b'\x00',
        value=0,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=1,
            little_endian=False,
        ),
        size=1,
        data=b'\x55',
        value=0x55,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=1,
            little_endian=True,
        ),
        size=1,
        data=b'\x55',
        value=0x55,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=2,
            little_endian=False,
        ),
        size=2,
        data=b'\x80\x01',
        value=-32767,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=2,
            little_endian=True,
        ),
        size=2,
        data=b'\x80\x00',
        value=0x0080,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=3,
            little_endian=False,
        ),
        size=3,
        data=b'\x80\x00\x55',
        value=-8388523,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=3,
            little_endian=True,
        ),
        size=3,
        data=b'\x80\x00\x55',
        value=0x550080,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=1,
            little_endian=False,
        ),
        size=1,
        data=b'\x00\x01',
        value=0,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=1,
            little_endian=False,
        ),
        size=1,
        data=b'\x55\x00',
        value=0x55,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=1,
            little_endian=True,
        ),
        size=1,
        data=b'\x55\x00',
        value=0x55,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=2,
            little_endian=False,
        ),
        size=2,
        data=b'\x80\x01\x00',
        value=-32767,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=2,
            little_endian=True,
        ),
        size=2,
        data=b'\x80\x00\x00',
        value=0x0080,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=3,
            little_endian=False,
        ),
        size=3,
        data=b'\x80\x00\x55\x00',
        value=-8388523,
    ),
    Sample(
        field=Field(
            type=FieldType.SIGNED_INTEGER,
            size=3,
            little_endian=True,
        ),
        size=3,
        data=b'\x80\x00\x55\x00',
        value=0x550080,
    ),
)

BEATS_VARIABLE_INTEGER_CASES: Final = (
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=1,
        data=b'\x80',
        value=0,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=1,
        data=b'\xff',
        value=127,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=2,
        data=b'\x00\x80',
        value=128,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=2,
        data=b'\x7f\xff',
        value=16511,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=3,
        data=b'\x00\x00\x80',
        value=16512,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=3,
        data=b'\x7f\x7f\xff',
        value=2113663,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=4,
        data=b'\x00\x00\x00\x80',
        value=2113664,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=1,
        data=b'\x80\x00',
        value=0,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=1,
        data=b'\xff\x00',
        value=127,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=2,
        data=b'\x00\x80\x00',
        value=128,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=2,
        data=b'\x7f\xff\x00',
        value=16511,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=3,
        data=b'\x00\x00\x80\x00',
        value=16512,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=3,
        data=b'\x7f\x7f\xff\x00',
        value=2113663,
    ),
    Sample(
        field=Field(
            type=FieldType.BEATS_VARIABLE_INTEGER,
        ),
        size=4,
        data=b'\x00\x00\x00\x80\x00',
        value=2113664,
    ),
)

PACKED_BCD_CASES: Final = (
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            extra=1,
        ),
        size=1,
        data=b'\x00',
        value=0,
    ),
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            extra=2,
        ),
        size=1,
        data=b'\x55',
        value=55,
    ),
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            extra=4,
        ),
        size=2,
        data=b'\x80\x00',
        value=8000,
    ),
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            extra=6,
        ),
        size=3,
        data=b'\x80\x00\x55',
        value=800055,
    ),
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            extra=5,
        ),
        size=3,
        data=b'\x00\x00\x55',
        value=55,
    ),
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            extra=1,
        ),
        size=1,
        data=b'\x00\x01',
        value=0,
    ),
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            extra=2,
        ),
        size=1,
        data=b'\x55\x01',
        value=55,
    ),
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            extra=4,
        ),
        size=2,
        data=b'\x80\x00\x01',
        value=8000,
    ),
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            extra=6,
        ),
        size=3,
        data=b'\x80\x00\x55\x01',
        value=800055,
    ),
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            extra=5,
        ),
        size=3,
        data=b'\x80\x00\x55\x01',
        value=55,
    ),
)

FLOAT_CASES: Final = (
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=2,
            little_endian=False,
        ),
        size=2,
        data=b'\x3c\x66',
        value=1.099609375,
    ),
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=2,
            little_endian=True,
        ),
        size=2,
        data=b'\x66\x3c',
        value=1.099609375,
    ),
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=4,
            little_endian=False,
        ),
        size=4,
        data=b'\x3f\x8c\xcc\xcd',
        value=1.100000023841858,
    ),
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=4,
            little_endian=True,
        ),
        size=4,
        data=b'\xcd\xcc\x8c\x3f',
        value=1.100000023841858,
    ),
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=8,
            little_endian=False,
        ),
        size=8,
        data=b'\x3f\xf1\x99\x99\x99\x99\x99\x9a',
        value=1.1,
    ),
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=8,
            little_endian=True,
        ),
        size=8,
        data=b'\x9a\x99\x99\x99\x99\x99\xf1\x3f',
        value=1.1,
    ),
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=2,
            little_endian=False,
        ),
        size=2,
        data=b'\x3c\x66\x00',
        value=1.099609375,
    ),
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=2,
            little_endian=True,
        ),
        size=2,
        data=b'\x66\x3c\x00',
        value=1.099609375,
    ),
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=4,
            little_endian=False,
        ),
        size=4,
        data=b'\x3f\x8c\xcc\xcd\x00',
        value=1.100000023841858,
    ),
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=4,
            little_endian=True,
        ),
        size=4,
        data=b'\xcd\xcc\x8c\x3f\x00',
        value=1.100000023841858,
    ),
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=8,
            little_endian=False,
        ),
        size=8,
        data=b'\x3f\xf1\x99\x99\x99\x99\x99\x9a\x00',
        value=1.1,
    ),
    Sample(
        field=Field(
            type=FieldType.FLOAT,
            size=8,
            little_endian=True,
        ),
        size=8,
        data=b'\x9a\x99\x99\x99\x99\x99\xf1\x3f\x00',
        value=1.1,
    ),
)

FIXED_STRING_CASES: Final = (
    Sample(
        field=Field(
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        size=4,
        data=b'\0\0\0\0',
        value=b'\0\0\0\0',
    ),
    Sample(
        field=Field(
            type=FieldType.FIXED_STRING,
            size=2,
        ),
        size=2,
        data=b'\0\0\0\0',
        value=b'\0\0',
    ),
)

VARIABLE_STRING_CASES: Final = (
    Sample(
        field=Field(
            type=FieldType.VARIABLE_STRING,
            extra=b'\x00',
        ),
        size=2,
        data=b'\x55\x00',
        value=b'\x55',
    ),
    Sample(
        field=Field(
            type=FieldType.VARIABLE_STRING,
            extra=b'\x80',
        ),
        size=2,
        data=b'\x55\x80',
        value=b'\x55',
    ),
    Sample(
        field=Field(
            type=FieldType.VARIABLE_STRING,
            extra=b'\x80',
        ),
        size=2,
        data=b'\x55\x80\x00',
        value=b'\x55',
    ),
    Sample(
        field=Field(
            type=FieldType.VARIABLE_STRING,
            extra=b'\x00',
        ),
        size=3,
        data=b'\x55\xAA\x00\x55\x00',
        value=b'\x55\xAA',
    ),
)

PASCAL_STRING_CASES: Final = (
    Sample(
        field=Field(
            type=FieldType.PASCAL_STRING,
            size=1,
            little_endian=False,
        ),
        size=1,
        data=b'\x00',
        value=b'',
    ),
    Sample(
        field=Field(
            type=FieldType.PASCAL_STRING,
            size=1,
            little_endian=True,
        ),
        size=4,
        data=b'\x03\x55\x01\x02\x04',
        value=b'\x55\x01\x02',
    ),
    Sample(
        field=Field(
            type=FieldType.PASCAL_STRING,
            size=2,
            little_endian=False,
        ),
        size=4,
        data=b'\x00\x02\x55\x55',
        value=b'\x55\x55',
    ),
    Sample(
        field=Field(
            type=FieldType.PASCAL_STRING,
            size=2,
            little_endian=True,
        ),
        size=4,
        data=b'\x02\x00\x55\x55',
        value=b'\x55\x55',
    ),
    Sample(
        field=Field(
            type=FieldType.PASCAL_STRING,
            size=2,
            little_endian=False,
        ),
        size=4,
        data=b'\x00\x02\x55\x55\x55',
        value=b'\x55\x55',
    ),
    Sample(
        field=Field(
            type=FieldType.PASCAL_STRING,
            size=2,
            little_endian=True,
        ),
        size=4,
        data=b'\x02\x00\x55\x55\x55',
        value=b'\x55\x55',
    ),
)

COMPOUND_CASES: Final = (
    Sample(
        field=Field(
            type=FieldType.COMPOUND,
            extra=(
                CompoundField(
                    type=CompoundFieldType.BCD,
                    size=4,
                    name='bcd',
                ),
                CompoundField(
                    type=CompoundFieldType.INTEGER,
                    size=2,
                    name='int',
                ),
                CompoundField(
                    type=CompoundFieldType.BOOLEAN,
                    name='bool1',
                ),
                CompoundField(
                    type=CompoundFieldType.BOOLEAN,
                    name='bool2',
                ),
            ),
        ),
        size=1,
        data=b'\x59',
        value={
            'bcd': 5,
            'int': 2,
            'bool1': False,
            'bool2': True,
        },
    ),
)

PACKABLE_INTEGER_CASES: Final = tuple(filter(lambda x: x.size == len(x.data), INTEGER_CASES))
PACKABLE_SIGNED_INTEGER_CASES: Final = tuple(filter(lambda x: x.size == len(x.data), SIGNED_INTEGER_CASES))
PACKABLE_BEATS_VARIABLE_INTEGER_CASES: Final = tuple(filter(lambda x: x.size == len(x.data), BEATS_VARIABLE_INTEGER_CASES))
PACKABLE_PACKED_BCD_CASES: Final = tuple(filter(lambda x: x.size == len(x.data), PACKED_BCD_CASES))
PACKABLE_FLOAT_CASES: Final = tuple(filter(lambda x: x.size == len(x.data), FLOAT_CASES))
PACKABLE_FIXED_STRING_CASES: Final = tuple(filter(lambda x: x.size == len(x.data), FIXED_STRING_CASES))
PACKABLE_VARIABLE_STRING_CASES: Final = tuple(filter(lambda x: x.size == len(x.data), VARIABLE_STRING_CASES))
PACKABLE_PASCAL_STRING_CASES: Final = tuple(filter(lambda x: x.size == len(x.data), PASCAL_STRING_CASES))
PACKABLE_COMPOUND_CASES: Final = tuple(filter(lambda x: x.size == len(x.data), COMPOUND_CASES))

_ALL_CASES: Final[tuple[tuple[Sample[int] | Sample[float] | Sample[bytes] | Sample[dict[str, int]], ...], ...]] = (
    INTEGER_CASES,
    SIGNED_INTEGER_CASES,
    BEATS_VARIABLE_INTEGER_CASES,
    PACKED_BCD_CASES,
    FLOAT_CASES,
    FIXED_STRING_CASES,
    VARIABLE_STRING_CASES,
    PASCAL_STRING_CASES,
    COMPOUND_CASES,
)

STRUCTURE_CASES: Final = tuple([
    (
        random.choice([
            x for x in c1 if x.size == len(x.data)
        ]),
        random.choice([
            x for x in c2 if x.size == len(x.data)
        ]),
    ) for (c1, c2) in product(_ALL_CASES, repeat=2)
])


@pytest.mark.parametrize('v, t, e', TRANSFORM_CASES)
def test_byte_order_transform(v: bytes, t: tuple[int], e: bytes) -> None:
    '''Test the byte_order_transform function’s behavior with valid inputs.'''
    assert byte_order_transform(v, t) == e


@pytest.mark.parametrize('case', INTEGER_CASES)
def test_unpack_integer(case: Sample) -> None:
    '''Test unpacking FieldType.INTEGER values.'''
    assert _unpack_integer(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_INTEGER_CASES)
def test_pack_integer(case: Sample) -> None:
    '''Test packing FieldType.INTEGER values.'''
    assert _pack_integer(case.value, case.field) == case.data


@pytest.mark.parametrize('case', SIGNED_INTEGER_CASES)
def test_unpack_signed_integer(case: Sample) -> None:
    '''Test unpacking FieldType.SIGNED_INTEGER values.'''
    assert _unpack_signed_integer(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_SIGNED_INTEGER_CASES)
def test_pack_signed_integer(case: Sample) -> None:
    '''Test packing FieldType.SIGNED_INTEGER values.'''
    assert _pack_signed_integer(case.value, case.field) == case.data


@pytest.mark.parametrize('case', BEATS_VARIABLE_INTEGER_CASES)
def test_unpack_beats_integer(case: Sample) -> None:
    '''Test unpacking FieldType.BEATS_VARIABLE_INTEGER values.'''
    assert _unpack_beats_integer(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_BEATS_VARIABLE_INTEGER_CASES)
def test_pack_beats_integer(case: Sample) -> None:
    '''Test packing FieldType.BEATS_VARIABLE_INTEGER values.'''
    assert _pack_beats_integer(case.value, case.field) == case.data


@pytest.mark.parametrize('case', PACKED_BCD_CASES)
def test_unpack_packed_bcd(case: Sample) -> None:
    '''Test unpacking FieldType.PACKED_BCD values.'''
    assert _unpack_packed_bcd(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_PACKED_BCD_CASES)
def test_pack_packed_bcd(case: Sample) -> None:
    '''Test packing FieldType.PACKED_BCD values.'''
    assert _pack_packed_bcd(case.value, case.field) == case.data


@pytest.mark.parametrize('case', FLOAT_CASES)
def test_unpack_float(case: Sample) -> None:
    '''Test unpacking FieldType.FLOAT values.'''
    # pytest.approx() is intentionally _not_ used here.
    # The test cases intentionally use the exact values represented, not approximations,
    # The unpack routine _must_ produces those exact values as well.
    assert _unpack_float(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_FLOAT_CASES)
def test_pack_float(case: Sample) -> None:
    '''Test packing FieldType.FLOAT values.'''
    assert _pack_float(case.value, case.field) == case.data


@pytest.mark.parametrize('case', FIXED_STRING_CASES)
def test_unpack_fixed_string(case: Sample) -> None:
    '''Test unpacking FieldType.FIXED_STRING values.'''
    assert _unpack_fixed_string(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_FIXED_STRING_CASES)
def test_pack_fixed_string(case: Sample) -> None:
    '''Test packing FieldType.FIXED_STRING values.'''
    assert _pack_fixed_string(case.value, case.field) == case.data


@pytest.mark.parametrize('case', VARIABLE_STRING_CASES)
def test_unpack_variable_string(case: Sample) -> None:
    '''Test unpacking FieldType.VARIABLE_STRING values.'''
    assert _unpack_variable_string(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_VARIABLE_STRING_CASES)
def test_pack_variable_string(case: Sample) -> None:
    '''Test packing FieldType.VARIABLE_STRING values.'''
    assert _pack_variable_string(case.value, case.field) == case.data


@pytest.mark.parametrize('case', PASCAL_STRING_CASES)
def test_unpack_pascal_string(case: Sample) -> None:
    '''Test unpacking FieldType.PASCAL_STRING values.'''
    assert _unpack_pascal_string(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_PASCAL_STRING_CASES)
def test_pack_pascal_string(case: Sample) -> None:
    '''Test packing FieldType.PASCAL_STRING values.'''
    assert _pack_pascal_string(case.value, case.field) == case.data


@pytest.mark.parametrize('case', COMPOUND_CASES)
def test_unpack_compound(case: Sample[dict[str, int | bool]]) -> None:
    '''Test unpacking FieldType.COMPOUND values.'''
    assert case.size == case.field.size

    d, c = _unpack_compound(case.data, case.field)
    v, _ = _unpack_integer(case.data, case.field)

    assert c == case.size
    assert isinstance(d, CompoundData)
    assert int(d) == v
    assert len(d) == len(case.value)
    assert dict(d) == case.value

    for idx, key in enumerate(case.value.keys()):
        assert d[idx] == case.value[key]


@pytest.mark.parametrize('case', PACKABLE_COMPOUND_CASES)
def test_pack_compound(case: Sample) -> None:
    '''Test packing FieldType.COMPOUND values.'''
    data = tuple(case.value.values())
    assert _pack_compound(data, case.field) == case.data


@pytest.mark.parametrize('case', STRUCTURE_CASES)
def test_Structure_size(case: tuple[Sample]) -> None:
    '''Test size computation for structures.'''
    s = Structure(tuple(map(lambda x: x.field, case)))

    if any(tuple(map(lambda x: x.field.variable, case))):
        assert s.size is None
    else:
        assert s.size == sum(map(lambda x: x.field.size, case))


@pytest.mark.parametrize('case', STRUCTURE_CASES)
def test_Structure_unpack(case: tuple[Sample, ...]) -> None:
    '''Test unpacking of structures.'''
    s = Structure(tuple(map(lambda x: x.field, case)))
    d = b''.join(tuple(map(lambda x: x.data, case)))

    parsed = s.unpack(d)

    for idx, item in enumerate(case):
        if item.field.type is FieldType.COMPOUND:
            value = parsed[idx]
            assert isinstance(value, CompoundData)
            assert dict(value) == item.value
        else:
            assert parsed[idx] == item.value


@pytest.mark.parametrize('case', STRUCTURE_CASES)
def test_Structure_pack(case: tuple[Sample, ...]) -> None:
    '''Test packing of structures.'''
    s = Structure(tuple(map(lambda x: x.field, case)))
    data = b''.join(tuple(map(lambda x: x.data, case)))
    values = []

    for item in case:
        if item.field.type is FieldType.COMPOUND:
            values.append(tuple(item.value.values()))
        else:
            values.append(item.value)

    assert s.pack(values) == data
