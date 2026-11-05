# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.util'''

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from frit.util import bytes_to_iec, get_sig

if TYPE_CHECKING:
    from typing import Any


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


def test_stringized_signature() -> None:
    '''Default signature inspection MUST preserve future-stringized annotations.'''
    def callback(value: int) -> int:
        return value

    signature = get_sig(callback)

    assert signature.parameters['value'].annotation == 'int'
    assert signature.return_annotation == 'int'
