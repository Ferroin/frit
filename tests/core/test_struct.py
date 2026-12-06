# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.struct'''

from array import array
from dataclasses import dataclass
from itertools import product
from typing import TYPE_CHECKING, Final, cast
lazy import subprocess
lazy import sys

import pytest

from frit.core import struct as binary_struct
from frit.core.struct import (
    _FIELD_UNPACKERS,
    CompoundData,
    CompoundField,
    CompoundFieldType,
    Data,
    Field,
    FieldType,
    Structure,
    _pack_beats_integer,
    _pack_compound,
    _pack_fixed_string,
    _pack_float,
    _pack_integer,
    _pack_packed_bcd,
    _pack_pascal_string,
    _pack_signed_integer,
    _pack_variable_string,
    _unpack_beats_integer,
    _unpack_compound,
    _unpack_fixed_string,
    _unpack_float,
    _unpack_integer,
    _unpack_packed_bcd,
    _unpack_pascal_string,
    _unpack_signed_integer,
    _unpack_variable_string,
    byte_order_transform,
)

if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.fixture(autouse=True, params=('native', 'python'))
def binary_backend(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.param == 'python':
        monkeypatch.setattr(binary_struct, '_use_native_struct', False)
    elif not binary_struct._use_native_struct:
        pytest.skip('frit.native.struct is unavailable')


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
    (b'abcd', (2, 3, 0, 1), b'cdab'),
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
            little_endian=True,
            extra=4,
        ),
        size=2,
        data=b'\x34\x12',
        value=1234,
    ),
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            little_endian=True,
            extra=5,
        ),
        size=3,
        data=b'\x45\x23\x01',
        value=12345,
    ),
    Sample(
        field=Field(
            type=FieldType.PACKED_BCD,
            little_endian=True,
            extra=6,
        ),
        size=3,
        data=b'\x56\x34\x12',
        value=123456,
    ),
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
        value=frozendict({
            'bcd': 5,
            'int': 2,
            'bool1': False,
            'bool2': True,
        }),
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

_ALL_CASES: Final[tuple[tuple[Sample[int] | Sample[float] | Sample[bytes] | Sample[frozendict[str, int | bool]], ...], ...]] = (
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

# Fixed representatives keep collection and coverage reproducible across workers.
STRUCTURE_CASES: Final = tuple(product(tuple(map(lambda cases: cases[0], _ALL_CASES)), repeat=2))


@pytest.mark.parametrize('v, t, e', TRANSFORM_CASES)
def test_byte_order_transform(v: bytes, t: tuple[int, ...], e: bytes) -> None:
    '''Test the byte_order_transform function’s behavior with valid inputs.'''
    assert byte_order_transform(v, t) == e


@pytest.mark.parametrize('v, t, e', TRANSFORM_CASES)
def test_bulk_byte_order_transform(v: bytes, t: tuple[int, ...], e: bytes) -> None:
    '''Transform multiple blocks equally when the permutation is passed as a list.'''
    assert byte_order_transform(v * 32, list(t)) == e * 32


def test_byte_order_transform_with_unexpected_word_size(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Use the generic transform when the native word size differs from the requested width.'''
    monkeypatch.setattr(binary_struct, 'array', lambda _: array('B'))
    assert byte_order_transform(b'abcd' * 32, (3, 2, 1, 0)) == b'dcba' * 32


@pytest.mark.parametrize('case', INTEGER_CASES)
def test_unpack_integer(case: Sample[int]) -> None:
    '''Test unpacking FieldType.INTEGER values.'''
    assert _unpack_integer(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_INTEGER_CASES)
def test_pack_integer(case: Sample[int]) -> None:
    '''Test packing FieldType.INTEGER values.'''
    assert _pack_integer(case.value, case.field) == case.data


@pytest.mark.parametrize('case', SIGNED_INTEGER_CASES)
def test_unpack_signed_integer(case: Sample[int]) -> None:
    '''Test unpacking FieldType.SIGNED_INTEGER values.'''
    assert _unpack_signed_integer(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_SIGNED_INTEGER_CASES)
def test_pack_signed_integer(case: Sample[int]) -> None:
    '''Test packing FieldType.SIGNED_INTEGER values.'''
    assert _pack_signed_integer(case.value, case.field) == case.data


@pytest.mark.parametrize('case', BEATS_VARIABLE_INTEGER_CASES)
def test_unpack_beats_integer(case: Sample[int]) -> None:
    '''Test unpacking FieldType.BEATS_VARIABLE_INTEGER values.'''
    assert _unpack_beats_integer(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_BEATS_VARIABLE_INTEGER_CASES)
def test_pack_beats_integer(case: Sample[int]) -> None:
    '''Test packing FieldType.BEATS_VARIABLE_INTEGER values.'''
    assert _pack_beats_integer(case.value, case.field) == case.data


def test_beats_integer_length_limit() -> None:
    '''BEATS integers are limited to 10-byte encodings in both directions.'''
    field = Field(type=FieldType.BEATS_VARIABLE_INTEGER)
    largest = (1 << 70) - 1
    encoded = _pack_beats_integer(largest, field)
    assert len(encoded) == 10
    assert _unpack_beats_integer(encoded, field) == (largest, 10)
    assert _unpack_beats_integer(bytes(9) + b'\x80', field)[1] == 10

    with pytest.raises(ValueError, match='exceeds 10 bytes'):
        _unpack_beats_integer(bytes(11), field)

    with pytest.raises(ValueError, match='exceeds 10 bytes'):
        _unpack_beats_integer(bytes(1024 * 1024), field)

    with pytest.raises(ValueError, match='terminator not found'):
        _unpack_beats_integer(bytes(10), field)

    with pytest.raises(ValueError, match='must fit in 10 bytes'):
        _pack_beats_integer(1 << 70, field)


@pytest.mark.parametrize('case', PACKED_BCD_CASES)
def test_unpack_packed_bcd(case: Sample[int]) -> None:
    '''Test unpacking FieldType.PACKED_BCD values.'''
    assert _unpack_packed_bcd(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_PACKED_BCD_CASES)
def test_pack_packed_bcd(case: Sample[int]) -> None:
    '''Test packing FieldType.PACKED_BCD values.'''
    assert _pack_packed_bcd(case.value, case.field) == case.data


@pytest.mark.parametrize('case', FLOAT_CASES)
def test_unpack_float(case: Sample[float]) -> None:
    '''Test unpacking FieldType.FLOAT values.'''
    # pytest.approx() is intentionally _not_ used here.
    # The test cases intentionally use the exact values represented, not approximations.
    # The unpack routine must produce those exact values as well.
    assert _unpack_float(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_FLOAT_CASES)
def test_pack_float(case: Sample[float]) -> None:
    '''Test packing FieldType.FLOAT values.'''
    assert _pack_float(case.value, case.field) == case.data


@pytest.mark.parametrize('case', FIXED_STRING_CASES)
def test_unpack_fixed_string(case: Sample[bytes]) -> None:
    '''Test unpacking FieldType.FIXED_STRING values.'''
    assert _unpack_fixed_string(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_FIXED_STRING_CASES)
def test_pack_fixed_string(case: Sample[bytes]) -> None:
    '''Test packing FieldType.FIXED_STRING values.'''
    assert _pack_fixed_string(case.value, case.field) == case.data


@pytest.mark.parametrize('case', VARIABLE_STRING_CASES)
def test_unpack_variable_string(case: Sample[bytes]) -> None:
    '''Test unpacking FieldType.VARIABLE_STRING values.'''
    assert _unpack_variable_string(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_VARIABLE_STRING_CASES)
def test_pack_variable_string(case: Sample[bytes]) -> None:
    '''Test packing FieldType.VARIABLE_STRING values.'''
    assert _pack_variable_string(case.value, case.field) == case.data


@pytest.mark.parametrize('case', PASCAL_STRING_CASES)
def test_unpack_pascal_string(case: Sample[bytes]) -> None:
    '''Test unpacking FieldType.PASCAL_STRING values.'''
    assert _unpack_pascal_string(case.data, case.field) == (case.value, case.size)


@pytest.mark.parametrize('case', PACKABLE_PASCAL_STRING_CASES)
def test_pack_pascal_string(case: Sample[bytes]) -> None:
    '''Test packing FieldType.PASCAL_STRING values.'''
    assert _pack_pascal_string(case.value, case.field) == case.data


@pytest.mark.parametrize('case', COMPOUND_CASES)
def test_unpack_compound(case: Sample[frozendict[str, int | bool]]) -> None:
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
def test_pack_compound(case: Sample[frozendict[str, int | bool]]) -> None:
    '''Test packing FieldType.COMPOUND values.'''
    data = tuple(case.value.values())
    assert _pack_compound(data, case.field) == case.data


@pytest.mark.parametrize('case', STRUCTURE_CASES)
def test_Structure_size(case: tuple[Sample[int | float | bytes | frozendict[str, int | bool]], ...]) -> None:
    '''Test size computation for structures.'''
    s = Structure(tuple(map(lambda x: x.field, case)))

    if any(tuple(map(lambda x: x.field.variable, case))):
        assert s.size is None
    else:
        assert s.size == sum(map(lambda x: x.field.size, case))


@pytest.mark.parametrize('case', STRUCTURE_CASES)
def test_Structure_unpack(case: tuple[Sample[int | float | bytes | frozendict[str, int | bool]], ...]) -> None:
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
def test_Structure_pack(case: tuple[Sample[int | float | bytes | frozendict[str, int | bool]], ...]) -> None:
    '''Test packing of structures.'''
    s = Structure(tuple(map(lambda x: x.field, case)))
    data = b''.join(tuple(map(lambda x: x.data, case)))
    values: list[int | float | bytes | tuple[int | bool, ...]] = []

    for item in case:
        if item.field.type is FieldType.COMPOUND:
            values.append(tuple(cast('frozendict[str, int | bool]', item.value).values()))
        else:
            values.append(cast('int | float | bytes', item.value))

    assert s.pack(values) == data


@pytest.mark.parametrize('transform', ((0, 0), (1,), (-1, 0), (0, 2)))
def test_invalid_transform(transform: tuple[int, ...]) -> None:
    '''Invalid permutations MUST retain the existing validation error.'''
    with pytest.raises(ValueError, match='Invalid transform matrix'):
        byte_order_transform(b'ab', transform)


def test_incomplete_block() -> None:
    '''An incomplete block MUST retain the existing data-length error.'''
    with pytest.raises(ValueError, match='Data length is invalid for specified transform'):
        byte_order_transform(b'abc', (1, 0))


def test_empty_data() -> None:
    '''An empty input with a valid transform MUST return no bytes.'''
    assert byte_order_transform(b'', (1, 0)) == b''


@pytest.mark.parametrize('field_type, size, extra, message', (
    (FieldType.INTEGER, 1, b'x', 'Extra data is not supported'),
    (FieldType.INTEGER, 0, None, 'Size must be a positive integer'),
    (FieldType.FLOAT, 3, None, 'Only sizes of 2, 4, or 8'),
    (FieldType.BEATS_VARIABLE_INTEGER, 1, None, 'User-specified size'),
    (FieldType.BEATS_STRING, 1, None, 'User-specified size'),
    (FieldType.VARIABLE_STRING, 0, None, 'one-item bytes'),
    (FieldType.VARIABLE_STRING, 0, b'', 'one-item bytes'),
    (FieldType.VARIABLE_STRING, 0, b'ab', 'one-item bytes'),
    (FieldType.PACKED_BCD, 0, None, 'integer number of digits'),
    (FieldType.PACKED_BCD, 0, 0, 'integer number of digits'),
    (FieldType.COMPOUND, 0, (1,), 'sequence of CompoundField'),
))
def test_invalid_field(field_type: FieldType, size: int, extra: object, message: str) -> None:
    '''Invalid field descriptions MUST fail before parsing any bytes.'''
    with pytest.raises(ValueError, match=message):
        Field(type=field_type, size=size, extra=extra)


@pytest.mark.parametrize('little_endian, names, message', (
    (True, ('a', 'b'), 'must be big endian'),
    (False, ('a', 'a'), 'names must be unique'),
))
def test_invalid_compound_field(little_endian: bool, names: tuple[str, str], message: str) -> None:
    '''Compound fields MUST have unique names and use big-endian bit order.'''
    fields = tuple(map(lambda name: CompoundField(type=CompoundFieldType.INTEGER, size=4, name=name), names))
    with pytest.raises(ValueError, match=message):
        Field(type=FieldType.COMPOUND, extra=fields, little_endian=little_endian)


def test_invalid_compound_bcd_width() -> None:
    '''BCD subfields MUST contain whole decimal digits.'''
    with pytest.raises(ValueError, match='exact multiple of 4'):
        CompoundField(type=CompoundFieldType.BCD, size=3)


@pytest.mark.parametrize('unpack, field', (
    (_unpack_integer, Field(type=FieldType.INTEGER, size=1)),
    (_unpack_signed_integer, Field(type=FieldType.SIGNED_INTEGER, size=1)),
    (_unpack_beats_integer, Field(type=FieldType.BEATS_VARIABLE_INTEGER)),
    (_unpack_packed_bcd, Field(type=FieldType.PACKED_BCD, extra=2)),
    (_unpack_float, Field(type=FieldType.FLOAT, size=4)),
    (_unpack_fixed_string, Field(type=FieldType.FIXED_STRING, size=1)),
    (_unpack_variable_string, Field(type=FieldType.VARIABLE_STRING, extra=b'\0')),
    (_unpack_pascal_string, Field(type=FieldType.PASCAL_STRING, size=1)),
    (_unpack_compound, COMPOUND_CASES[0].field),
))
def test_insufficient_data(unpack: Callable[[bytes, Field], object], field: Field) -> None:
    '''Every encoding MUST reject input too short to contain its value.'''
    with pytest.raises(ValueError, match='Insufficient data'):
        unpack(b'', field)


@pytest.mark.parametrize('value', (-129, 128))
def test_signed_integer_out_of_range(value: int) -> None:
    '''Signed integer packing MUST reject values beyond both endpoints.'''
    with pytest.raises(ValueError, match='out of range'):
        _pack_signed_integer(value, Field(type=FieldType.SIGNED_INTEGER, size=1))


@pytest.mark.parametrize('value', (-128, 127))
def test_signed_integer_endpoints(value: int) -> None:
    '''Both two's-complement endpoints MUST be representable.'''
    field = Field(type=FieldType.SIGNED_INTEGER, size=1)
    assert _unpack_signed_integer(_pack_signed_integer(value, field), field) == (value, 1)


@pytest.mark.parametrize('data', (b'\0', b'\x7f\0'))
def test_unterminated_beats_integer(data: bytes) -> None:
    '''BEATS integers MUST contain a byte with its high bit set.'''
    with pytest.raises(ValueError, match='Integer terminator not found'):
        _unpack_beats_integer(data, Field(type=FieldType.BEATS_VARIABLE_INTEGER))


@pytest.mark.parametrize('value, digits, expected', ((1, 1, b'\x01'), (123, 3, b'\x01\x23'), (12, 5, b'\0\0\x12')))
def test_packed_bcd_padding(value: int, digits: int, expected: bytes) -> None:
    '''Odd decimal widths MUST be padded to whole bytes before hexadecimal conversion.'''
    field = Field(type=FieldType.PACKED_BCD, extra=digits)
    assert _pack_packed_bcd(value, field) == expected
    assert _unpack_packed_bcd(expected, field) == (value, len(expected))


def test_beats_string_structure() -> None:
    '''BEATS strings MUST mark their structure as variable-width and consume their length prefix.'''
    structure = Structure((Field(type=FieldType.BEATS_STRING, name='text'),))
    assert structure.size is None
    assert structure.pack((b'abc',)) == b'\x83abc'
    data = structure.unpack(b'\x83abc')
    assert data['text'] == b'abc'
    assert data.size == 4
    with pytest.raises(ValueError, match='Insufficient data'):
        structure.unpack(b'\x83ab')


def test_named_data_and_transform() -> None:
    '''Named data MUST support mapping access, equality, hashing, and byte transformations.'''
    structure = Structure((Field(type=FieldType.INTEGER, size=2, name='number'),), transform=(1, 0))
    data = structure.unpack(b'\x01\x02')
    assert isinstance(data, Data)
    assert data['number'] == data[0] == 0x0201
    assert tuple(data) == ('number',)
    assert len(data) == 1
    assert 'number' in data
    assert 0 in data
    assert 'missing' not in data
    assert 1 not in data
    assert None not in data
    assert data == structure.unpack(b'\x01\x02')
    assert data != object()
    assert hash(data) == hash(structure.unpack(b'\x01\x02'))
    assert data.size == 2
    with pytest.raises(KeyError):
        data['missing']
    with pytest.raises(IndexError):
        data[None]
    with pytest.raises(ValueError, match='does not match structure size'):
        structure.unpack(b'\x01')
    with pytest.raises(ValueError, match='Invalid type'):
        structure.pack((b'wrong',))


def test_structure_uses_overridden_field_names() -> None:
    '''Decode using the names exposed by a subclass's fields property.'''
    class RenamedStructure(Structure):
        __slots__ = ()

        @property
        def fields(self: RenamedStructure) -> tuple[Field, ...]:
            return (Field(type=FieldType.INTEGER, size=1, name='current'),)

    structure = RenamedStructure((Field(type=FieldType.INTEGER, size=1, name='original'),))
    assert dict(structure.unpack(b'\x12')) == {'current': 0x12}
    assert dict(structure.unpack(b'\x34')) == {'current': 0x34}


def test_structure_validation() -> None:
    '''Structures MUST reject duplicate names and invalid byte permutations.'''
    field = Field(type=FieldType.INTEGER, size=1, name='duplicate')
    with pytest.raises(ValueError, match='names must be unique'):
        Structure((field, field))
    with pytest.raises(ValueError, match='Invalid transform'):
        Structure((field,), transform=(1, 1))


@pytest.mark.parametrize('values', ((), (1,), (1, 2, 3)))
def test_structure_pack_arity(values: tuple[int, ...]) -> None:
    '''Packing MUST reject missing and surplus values.'''
    field = Field(type=FieldType.INTEGER, size=1)
    structure = Structure((field, field))
    with pytest.raises(ValueError, match='Incorrect number of fields'):
        structure.pack(values)
    assert structure.pack((1, 2)) == b'\x01\x02'


def test_structure_pack_empty() -> None:
    '''An empty structure MUST accept exactly zero values.'''
    assert Structure(()).pack(()) == b''
    with pytest.raises(ValueError, match='Incorrect number of fields'):
        Structure(()).pack((1,))


@pytest.mark.parametrize('transform, encoded', (
    ((0, 1, 2), b'\x12\x34\x56'),
    ((1, 0, 2), b'\x34\x12\x56'),
    ((1, 2, 0), b'\x56\x12\x34'),
))
def test_structure_pack_transform(transform: tuple[int, ...], encoded: bytes) -> None:
    '''Packing MUST invert the decoding permutation, including three-cycles.'''
    structure = Structure((Field(type=FieldType.INTEGER, size=3),), transform=transform)
    assert structure.pack((0x123456,)) == encoded
    assert structure.unpack(structure.pack((0x123456,)))[0] == 0x123456


def test_structure_pack_transform_multiple_blocks() -> None:
    '''Encoding MUST apply the inverse permutation to every complete block.'''
    field = Field(type=FieldType.INTEGER, size=2)
    structure = Structure((field, field), transform=(1, 0))
    assert structure.pack((0x1234, 0x5678)) == b'\x34\x12\x78\x56'
    assert tuple(structure.unpack(structure.pack((0x1234, 0x5678))).values()) == (0x1234, 0x5678)


def test_data_equality_includes_length() -> None:
    '''A common value prefix MUST NOT make different-length data equal.'''
    field = Field(type=FieldType.INTEGER, size=1)
    empty = Structure(()).unpack(b'')
    short = Structure((field,)).unpack(b'\x01')
    long = Structure((field, field)).unpack(b'\x01\x02')
    equal = Structure((field,)).unpack(b'\x01')
    assert empty != short and short != empty
    assert short != long and long != short
    assert short == equal and hash(short) == hash(equal)
    assert len({empty, short, long, equal}) == 3


def test_compound_equality_includes_length() -> None:
    '''Compound equality MUST compare complete subfield sequences.'''
    subfield = CompoundField(type=CompoundFieldType.INTEGER, size=4)
    short_field = Field(type=FieldType.COMPOUND, extra=(subfield,))
    long_field = Field(type=FieldType.COMPOUND, extra=(subfield, subfield))
    short = CompoundData(b'\x01', short_field)
    long = CompoundData(b'\x12', long_field)
    equal = CompoundData(b'\x01', short_field)
    assert short != long and long != short
    assert short == equal and hash(short) == hash(equal)
    assert len({short, long, equal}) == 2


@pytest.mark.parametrize('pack, field, value, message', (
    (_pack_integer, Field(type=FieldType.INTEGER, size=1), -1, 'out of range'),
    (_pack_integer, Field(type=FieldType.INTEGER, size=1), 256, 'out of range'),
    (_pack_beats_integer, Field(type=FieldType.BEATS_VARIABLE_INTEGER), -1, 'non-negative'),
    (_pack_packed_bcd, Field(type=FieldType.PACKED_BCD, extra=2), -1, 'non-negative'),
    (_pack_packed_bcd, Field(type=FieldType.PACKED_BCD, extra=2), 100, 'too many digits'),
))
def test_invalid_integer_packing(pack: Callable[[int, Field], bytes], field: Field, value: int, message: str) -> None:
    '''Integer encodings MUST reject negative unsigned values and overflowing widths.'''
    with pytest.raises(ValueError, match=message):
        pack(value, field)


@pytest.mark.parametrize('pack, field, value, message', (
    (_pack_fixed_string, Field(type=FieldType.FIXED_STRING, size=1), b'ab', 'too long'),
    (_pack_pascal_string, Field(type=FieldType.PASCAL_STRING, size=1), b'a' * 256, 'too long'),
))
def test_invalid_string_packing(pack: Callable[[bytes, Field], bytes], field: Field, value: bytes, message: str) -> None:
    '''String packers MUST enforce their declared size limits.'''
    with pytest.raises(ValueError, match=message):
        pack(value, field)


@pytest.mark.parametrize('unpack, field, value, message', (
    (_unpack_variable_string, Field(type=FieldType.VARIABLE_STRING, extra=b'\0'), b'abc', 'terminator not found'),
    (_unpack_pascal_string, Field(type=FieldType.PASCAL_STRING, size=1), b'\x03ab', 'Insufficient data'),
))
def test_invalid_string_unpacking(unpack: Callable[[bytes, Field], object], field: Field, value: bytes, message: str) -> None:
    '''String unpackers MUST require a terminator or the entire declared payload.'''
    with pytest.raises(ValueError, match=message):
        unpack(value, field)


@pytest.mark.parametrize('kind, width, value, error', (
    (CompoundFieldType.BOOLEAN, 1, 1, TypeError),
    (CompoundFieldType.INTEGER, 4, b'x', TypeError),
    (CompoundFieldType.INTEGER, 4, -1, ValueError),
    (CompoundFieldType.INTEGER, 4, 16, ValueError),
    (CompoundFieldType.BCD, 4, b'x', TypeError),
    (CompoundFieldType.BCD, 4, -1, ValueError),
    (CompoundFieldType.BCD, 4, 10, ValueError),
))
def test_invalid_compound_packing(kind: CompoundFieldType, width: int, value: object, error: type[Exception]) -> None:
    '''Compound values MUST conform to the type and bit width of each subfield.'''
    field = Field(type=FieldType.COMPOUND, extra=(CompoundField(type=kind, size=width),))
    with pytest.raises(error):
        _pack_compound((cast('int | bool', value),), field)


def test_compound_data_mapping() -> None:
    '''Unnamed compound data MUST support numeric access, equality, and hashing.'''
    field = Field(type=FieldType.COMPOUND, extra=(CompoundField(type=CompoundFieldType.INTEGER, size=4),))
    data = CompoundData(b'\x07', field)
    assert tuple(data) == (0,)
    assert data[0] == 7
    assert int(data) == 7
    assert data != 7
    assert data != 8
    assert data == CompoundData(b'\x07', field)
    assert data != CompoundData(b'\x08', field)
    assert data != object()
    assert hash(data) == hash(CompoundData(b'\x07', field))
    with pytest.raises(ValueError, match='Incorrect number of subfields'):
        _pack_compound((), field)


def test_compound_integer_hash_contract() -> None:
    '''Compound values MUST remain distinct from integers in both comparison directions.'''
    small = Field(type=FieldType.COMPOUND, extra=(CompoundField(type=CompoundFieldType.INTEGER, size=4),))
    wide = Field(type=FieldType.COMPOUND, extra=(CompoundField(type=CompoundFieldType.INTEGER, size=8),))
    a = CompoundData(b'\x01', small)
    b = CompoundData(b'\x01', wide)
    assert a == b and hash(a) == hash(b)
    assert a != 1 and 1 != a
    assert int(a) == int(b) == 1
    mapping = {a: 'compound', 1: 'integer'}
    assert len(mapping) == 2
    assert mapping[b] == 'compound'
    assert mapping[1] == 'integer'


OFFSET_CASES: Final = tuple(item for cases in _ALL_CASES for item in cases if len(item.data) >= item.size)


@pytest.mark.parametrize('case', OFFSET_CASES)
def test_unpack_at_offset(case: Sample[int | float | bytes | frozendict[str, int | bool]]) -> None:
    '''Unpacking a field at an offset matches unpacking the data on its own.'''
    unpack = _FIELD_UNPACKERS[case.field.type]
    data = b'\xff' * 3 + case.data
    assert unpack(data, case.field, 3) == unpack(case.data, case.field)


@pytest.mark.parametrize('field', (
    Field(type=FieldType.INTEGER, size=2),
    Field(type=FieldType.SIGNED_INTEGER, size=2),
    Field(type=FieldType.BEATS_VARIABLE_INTEGER),
    Field(type=FieldType.PACKED_BCD, size=2, extra=4),
    Field(type=FieldType.FLOAT, size=4),
    Field(type=FieldType.FIXED_STRING, size=2),
    Field(type=FieldType.VARIABLE_STRING, extra=b'\0'),
    Field(type=FieldType.PASCAL_STRING, size=1),
    Field(type=FieldType.BEATS_STRING),
))
def test_unpack_short_data_at_offset(field: Field) -> None:
    '''Data before the offset does not count towards the data available to a field.'''
    with pytest.raises(ValueError):
        _FIELD_UNPACKERS[field.type](b'\x01\x00\x00\x00\x80', field, 4 if field.size > 1 else 5)


def test_unpack_string_lengths_at_offset() -> None:
    '''Length-prefixed strings at an offset check their length against the data after the offset.'''
    pascal = Field(type=FieldType.PASCAL_STRING, size=1)
    beats = Field(type=FieldType.BEATS_STRING)
    terminated = Field(type=FieldType.VARIABLE_STRING, extra=b'\0')
    assert _FIELD_UNPACKERS[FieldType.PASCAL_STRING](b'\x02\x02ab', pascal, 1) == (b'ab', 3)
    assert _FIELD_UNPACKERS[FieldType.BEATS_STRING](b'\x82\x82ab', beats, 1) == (b'ab', 3)
    assert _FIELD_UNPACKERS[FieldType.VARIABLE_STRING](b'x\0ab\0', terminated, 2) == (b'ab', 3)
    with pytest.raises(ValueError):
        _FIELD_UNPACKERS[FieldType.PASCAL_STRING](b'\x01\x02a', pascal, 1)
    with pytest.raises(ValueError):
        _FIELD_UNPACKERS[FieldType.BEATS_STRING](b'\x81\x82a', beats, 1)
    with pytest.raises(ValueError, match='terminator not found'):
        _FIELD_UNPACKERS[FieldType.VARIABLE_STRING](b'a\0bc', terminated, 2)


def test_Structure_unpack_at_offset() -> None:
    '''Structures unpack at an offset, and offsets outside the data are rejected.'''
    s = Structure((Field(type=FieldType.INTEGER, size=2), Field(type=FieldType.FIXED_STRING, size=2)))
    data = b'xyz\x01\x02ab'
    parsed = s.unpack(data, 3)
    assert tuple(parsed.values()) == (0x0102, b'ab')
    assert parsed.size == 4
    assert s.unpack(data[3:]) == parsed
    with pytest.raises(ValueError, match='does not match structure size'):
        s.unpack(data, 4)
    for offset in (-1, len(data) + 1):
        with pytest.raises(ValueError, match='Offset is outside'):
            s.unpack(data, offset)


def test_Structure_unpack_transform_at_offset() -> None:
    '''Byte order transforms apply only to the data from the offset onwards.'''
    s = Structure((Field(type=FieldType.FIXED_STRING, size=4),), transform=(1, 0))
    assert s.unpack(b'zzbadc', 2)[0] == b'abcd'


def test_pack_fixed_string_too_long() -> None:
    '''The error for an oversized fixed string MUST report the field size.'''
    with pytest.raises(ValueError, match='fixed string of size 2$'):
        _pack_fixed_string(b'abc', Field(type=FieldType.FIXED_STRING, size=2))


def test_Structure_pack_float_from_int() -> None:
    '''FLOAT fields MUST accept integer values, as struct.pack() does.'''
    s = Structure((Field(type=FieldType.FLOAT, size=4),))
    assert s.pack((2,)) == s.pack((2.0,))
    assert s.unpack(s.pack((2,)))[0] == 2.0
    with pytest.raises(ValueError, match='Invalid type'):
        s.pack((b'x',))


def test_compound_unusual_layouts() -> None:
    '''Wide subfields and mutable compound descriptions preserve their Python behavior.'''
    wide = CompoundField(type=CompoundFieldType.INTEGER, size=81, name='wide')
    structure = Structure((Field(type=FieldType.COMPOUND, extra=(wide,)),))
    number = (1 << 81) - 1
    data = b'\x01' + b'\xff' * 10
    assert structure.pack(((number,),)) == data
    assert cast('CompoundData', structure.unpack(data)[0])['wide'] == number

    subfields = [CompoundField(type=CompoundFieldType.INTEGER, size=8, name='initial')]
    structure = Structure((Field(type=FieldType.COMPOUND, extra=subfields),))
    subfields[0] = CompoundField(type=CompoundFieldType.BCD, size=8, name='updated')
    assert structure.pack(((12,),)) == b'\x12'
    assert dict(cast('CompoundData', structure.unpack(b'\x12')[0])) == {'updated': 12}


def test_compound_preserves_padding_and_int_subclasses() -> None:
    '''The packed integer includes pad bits, and custom int operations are preserved.'''
    class PackedInt(int):
        __slots__ = ()

        def __ror__(self: PackedInt, other: int) -> int:
            return other | 3

    spec = Field(type=FieldType.COMPOUND, extra=(CompoundField(type=CompoundFieldType.INTEGER, size=3),))
    structure = Structure((spec,))
    data = cast('CompoundData', structure.unpack(b'\xfa')[0])
    assert int(data) == 0xfa
    assert data[0] == 2
    assert structure.pack(((PackedInt(1),),)) == b'\x03'


def test_all_transforms_dispatch_to_native(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Empty, identity, and general transforms use the native entry point when installed.'''
    pytest.importorskip('frit.native.struct')
    monkeypatch.setattr(binary_struct, '_use_native_struct', True)
    native = binary_struct._native_struct
    original = native.byte_order_transform
    sizes: list[int] = []

    def transform(data: bytes, indices: tuple[int, ...]) -> bytes:
        sizes.append(len(data))
        return original(data, indices)

    monkeypatch.setattr(native, 'byte_order_transform', transform)
    assert byte_order_transform(b'', (1, 0)) == b''
    assert byte_order_transform(b'abc', (0, 1, 2)) == b'abc'
    assert byte_order_transform(b'abc', (2, 0, 1)) == b'cab'
    assert byte_order_transform(bytes((1, 2)), (1, 0)) == bytes((2, 1))
    assert sizes == [0, 3, 3, 2]


def test_backend_import_without_native_package() -> None:
    '''A new process can use every Python codec without access to the native package.'''
    code = '''
import sys
sys.modules['frit.native.struct'] = None
from frit.core import struct
assert not struct._use_native_struct
assert struct.byte_order_transform(bytes((1, 2)), (1, 0)) == bytes((2, 1))
beats = struct.Structure((struct.Field(type=struct.FieldType.BEATS_VARIABLE_INTEGER),))
assert beats.unpack(bytes((0x80,)))[0] == 0
subfield = struct.CompoundField(type=struct.CompoundFieldType.INTEGER, size=8)
compound = struct.Structure((struct.Field(type=struct.FieldType.COMPOUND, extra=(subfield,)),))
assert compound.pack(((5,),)) == bytes((5,))
assert compound.unpack(bytes((5,)))[0][0] == 5
'''
    result = subprocess.run((sys.executable, '-I', '-c', code), capture_output=True, text=True, check=False, timeout=15)
    assert result.returncode == 0, result.stderr
