# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.types.frozen'''

from __future__ import annotations

__lazy_modules__: Final = (
    'collections',
    'frit.core.types.frozen',
    'pathlib',
    'pytest',
    'types',
    'typing',
)

import sys

from collections import OrderedDict
from pathlib import Path
from types import MappingProxyType
from typing import Final

import pytest

from frit.core.types.frozen import deepfreeze, frozendict


def test_frozendict_source() -> None:
    '''Check that the builtin frozendict type is used when available.'''
    if sys.version_info >= (3, 15):
        import builtins

        assert frozendict is builtins.frozendict
    else:
        import frozendict as pkg

        assert frozendict is pkg.frozendict


@pytest.mark.parametrize('v', (
    None,
    True,
    1,
    1.5,
    'abc',
    b'abc',
    Path('/a/b'),
    MappingProxyType({'a': [1]}),
))
def test_deepfreeze_passthrough(v: object) -> None:
    '''Check that non-container values are returned unchanged.'''
    assert deepfreeze(v) is v


@pytest.mark.parametrize('v, expected', (
    ([], ()),
    ([1, [2, 3]], (1, (2, 3))),
    ((1, [2]), (1, (2,))),
    ({1, 2}, frozenset({1, 2})),
    (frozenset({(1, 2)}), frozenset({(1, 2)})),
    ({}, frozendict()),
    ({'a': [1, {'b': [2]}]}, frozendict({'a': (1, frozendict({'b': (2,)}))})),
    (OrderedDict(a=[1]), frozendict(a=(1,))),
))
def test_deepfreeze_containers(v: object, expected: object) -> None:
    '''Check that containers are converted recursively to immutable types.'''
    result = deepfreeze(v)

    assert result == expected
    assert type(result) is type(expected)
    hash(result)


def test_deepfreeze_nested_types() -> None:
    '''Check that nested containers are converted to the correct types.'''
    result = deepfreeze({'a': [{'b': {1}}]})

    assert isinstance(result, frozendict)
    inner = result['a']
    assert type(inner) is tuple
    assert type(inner[0]) is frozendict
    assert type(inner[0]['b']) is frozenset
