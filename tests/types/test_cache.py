# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.types.struct'''

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from frit.types.cache import Cache

if TYPE_CHECKING:
    from typing import Any


@pytest.mark.parametrize('v', (
    None,
    0,
    -10,
    1.0,
    '30',
))
def test_cache_maxsize_rejection(v: Any) -> None:
    '''Test that only a positive integer is supported for maxsize.'''
    with pytest.raises(ValueError):
        Cache(maxsize=v)


def test_cache_membership() -> None:
    '''Test that membership checks for Caches objects.'''
    cache: Cache[int, int] = Cache()
    cache[0] = 2
    cache[1] = 3

    assert 0 in cache
    assert 1 in cache

    assert 2 not in cache
    assert 3 not in cache

    del cache[0]

    assert 0 not in cache


def test_cache_length() -> None:
    '''Test len() on Cache objects.'''
    cache: Cache[int, int] = Cache()

    assert len(cache) == 0

    cache[0] = 2
    cache[1] = 3

    assert len(cache) == 2

    del cache[0]

    assert len(cache) == 1


def test_cache_iter() -> None:
    '''Test that iteration of Cache objects works.'''
    cache: Cache[int, int] = Cache()
    cache[0] = 2
    cache[1] = 3

    keys = tuple(cache)

    assert keys == (0, 1)


def test_cache_lookup() -> None:
    '''Test that item lookups in Cache objects work.'''
    cache: Cache[int, int] = Cache()

    cache[0] = 2
    cache[1] = 3

    assert cache[0] == 2
    assert cache[1] == 3

    with pytest.raises(KeyError):
        cache[2]

    del cache[0]

    with pytest.raises(KeyError):
        cache[0]


def test_cache_del_idempotent() -> None:
    '''Test that item deletion in Cache objects is idempotent.'''
    cache: Cache[int, int] = Cache()

    cache[0] = 2
    cache[1] = 3

    del cache[0]
    del cache[0]


def test_cache_clear() -> None:
    '''Test that clearing a Cache object works correctly.'''
    cache: Cache[int, int] = Cache()

    cache[0] = 2
    cache[1] = 3

    cache.clear()

    assert len(cache) == 0

    with pytest.raises(KeyError):
        cache[0]

    with pytest.raises(KeyError):
        cache[1]


def test_cache_metrics() -> None:
    '''Test metric properties for Cache objects.'''
    cache: Cache[int, int] = Cache(maxsize=32)

    cache[0] = 2
    cache[1] = 3

    assert cache.hits == 0
    assert cache.misses == 0
    assert cache.maxsize == 32

    cache[0]
    cache[0]

    assert cache.hits == 2
    assert cache.misses == 0
    assert cache.maxsize == 32

    for f in range(0, 3):
        with pytest.raises(KeyError):
            cache[2]

    assert cache.hits == 2
    assert cache.misses == 3
    assert cache.maxsize == 32

    del cache[0]

    assert cache.hits == 2
    assert cache.misses == 3
    assert cache.maxsize == 32

    cache[1] = 4

    assert cache.hits == 2
    assert cache.misses == 3
    assert cache.maxsize == 32

    cache.clear()

    assert cache.hits == 0
    assert cache.misses == 0
    assert cache.maxsize == 32


def test_cache_lru() -> None:
    '''Test LRU behavior of Cache objects.'''
    cache: Cache[int, int] = Cache(maxsize=4)

    cache[0] = 5
    cache[1] = 6
    cache[2] = 7
    cache[3] = 8

    assert cache[0] == 5
    assert cache[1] == 6
    assert cache[2] == 7
    assert cache[3] == 8

    cache[0] = 9

    assert cache[0] == 9

    cache[4] = 10

    with pytest.raises(KeyError):
        cache[1]

    assert cache[0] == 9
    assert cache[2] == 7
    assert cache[3] == 8
    assert cache[4] == 10
