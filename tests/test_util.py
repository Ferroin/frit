# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.util'''

from __future__ import annotations

from typing import Any

import pytest

from pyrmtk.util import bytes_to_iec, decode_bcd


@pytest.mark.parametrize('v', (
    None,
    10.0,
    'foo',
    b'bar',
))
def test_bytes_to_iec_invalid_types(v: Any) -> None:
    '''Test that bytes_to_iec rejects arguments of the wrong type.'''
    with pytest.raises(TypeError):
        bytes_to_iec(v)


@pytest.mark.parametrize('v', (
    -1,
    -1000,
    -1000000,
))
def test_bytes_to_iec_invalid_values(v: int) -> None:
    '''Test that bytes_to_iec rejects arguments with invalid values.'''
    with pytest.raises(ValueError):
        bytes_to_iec(v)


@pytest.mark.parametrize('v,e', (
    (0, '0.000 B'),
    (10, '10.000 B'),
    (1000, '1000.000 B'),
    (1024, '1.000 KiB'),
    (1024 ** 2, '1.000 MiB'),
    (1024 ** 3, '1.000 GiB'),
    (1024 ** 4, '1.000 TiB'),
))
def test_iec_to_bytes(v: int, e: str) -> None:
    '''Test that bytes_to_iec with valid arguments.'''
    assert bytes_to_iec(v) == e


@pytest.mark.parametrize('v, e', (
    (0, 0),
    (b'\0\0\0\0', 0),
    (1, 1),
    (b'\x99', 99),
    (b'\x99\x99', 9999),
    (0x99, 99),
    (0x9999, 9999),
))
def test_decode_bcd(v: int | bytes, e: int) -> None:
    '''Test that decode_bcd works correctly for valid input.'''
    assert decode_bcd(v) == e


@pytest.mark.parametrize('v', (
    0xa,
    0xb,
    0xc,
    0xd,
    0xe,
    0xf,
    0xf0,
    b'\x0a',
))
def test_decode_invalid_bcd(v: int | bytes) -> None:
    '''Test that decode_bcd rejects invalid input.'''
    with pytest.raises(ValueError):
        decode_bcd(v)
