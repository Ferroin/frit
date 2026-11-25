# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.types.frozen'''

from collections import OrderedDict
from pathlib import Path
from types import MappingProxyType
from typing import Self

import pytest

lazy from frit.core.types.frozen import deepfreeze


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


@pytest.mark.parametrize('v', (
    (),
    (1, 'a', (2, frozenset({3}))),
    frozenset(),
    frozenset({(1, 2), 'a'}),
    (Path('/a'), frozendict(a=(1,))),
))
def test_deepfreeze_hashable_unchanged(v: object) -> None:
    '''Tuples and frozensets that can already be hashed MUST be returned unchanged.'''
    assert deepfreeze(v) is v


def test_deepfreeze_unhashable_contents() -> None:
    '''Tuples and frozensets holding values that cannot be hashed MUST have those values converted.'''
    assert deepfreeze(((1, [2]), {3})) == ((1, (2,)), frozenset({3}))

    class Unhashable:
        '''Defining __eq__ without __hash__ makes instances unhashable.'''
        __slots__ = ()

        def __eq__(self: Self, other: object) -> bool:
            return self is other

    value = Unhashable()
    result = deepfreeze((value,))
    assert type(result) is tuple and result[0] is value


def test_deepfreeze_refreeze() -> None:
    '''Freezing an already frozen value MUST return it unchanged.'''
    frozen = deepfreeze((Path('/a'), (), {'patches': [Path('/b')], 'autopatch': True}, ((1, 2), None)))
    assert type(frozen) is tuple
    assert deepfreeze(frozen) is frozen

