# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.lru.'''

from typing import TYPE_CHECKING

lazy import pytest

lazy from frit.core.dat.lru import LRUCache

if TYPE_CHECKING:
    from collections.abc import Callable


def test_lru_discards_least_recently_used() -> None:
    '''The cache MUST keep at most `capacity` values, discarding the least recently used first.'''
    cache: LRUCache[str, int] = LRUCache(2)
    loads: list[str] = []

    def loader(key: str, value: int) -> Callable[[], int]:
        def load() -> int:
            loads.append(key)
            return value

        return load

    assert cache.capacity == 2
    assert cache.get('a', loader('a', 1)) == 1
    assert cache.get('b', loader('b', 2)) == 2
    assert cache.get('a', loader('a', 99)) == 1
    assert cache.get('c', loader('c', 3)) == 3
    assert len(cache) == 2
    assert 'a' in cache and 'c' in cache and 'b' not in cache
    assert cache.get('b', loader('b', 4)) == 4
    assert loads == ['a', 'b', 'c', 'b']

    cache.clear()
    assert len(cache) == 0


def test_lru_unlimited() -> None:
    '''A capacity of None MUST keep every value.'''
    cache: LRUCache[int, int] = LRUCache(None)

    def constant(value: int) -> Callable[[], int]:
        return lambda: value

    for n in range(100):
        cache.get(n, constant(n))

    assert cache.capacity is None
    assert len(cache) == 100


def test_lru_invalid_capacity() -> None:
    '''Capacities below 1 MUST be rejected.'''
    with pytest.raises(ValueError, match='at least 1'):
        LRUCache(0)
