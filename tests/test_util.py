# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.util'''

from __future__ import annotations

from typing import Any

import pytest

from pyrmtk.util import FrozenMap, bytes_to_iec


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


@pytest.mark.parametrize('v', (
    dict(),
    {1: 2},
    {1: 2, 3: 4, 5: 6},
))
def test_FrozenMap_len(v: dict) -> None:
    '''Test that len() works correctly on FrozenMap instances.'''
    assert len(FrozenMap(v)) == len(v)


@pytest.mark.parametrize('v', (
    dict(),
    {1: 2},
    {1: 2, 3: 4, 5: 6},
))
def test_FrozenMap_iter(v: dict) -> None:
    '''Test that iteration works correctly on FrozenMap instances.'''
    for a, b in zip(v, FrozenMap(v)):
        assert a == b


@pytest.mark.parametrize('v', (
    dict(),
    {1: 2},
    {1: 2, 3: 4, 5: 6},
))
def test_FrozenMap_getitem(v: dict) -> None:
    '''Test that item lookup works correctly on FrozenMap instances.'''
    m = FrozenMap(v)

    for k in v:
        assert v[k] == m[k]
