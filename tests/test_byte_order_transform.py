# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Validation and empty-input tests for blockwise byte-order transformations.'''

from __future__ import annotations

import pytest

from frit.struct import byte_order_transform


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
