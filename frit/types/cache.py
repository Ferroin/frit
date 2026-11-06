# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Custom class for LRU caches.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'collections',
    'collections.abc',
    'frozendict',
    'typing',
)

from collections import OrderedDict
from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING

from frozendict import deepfreeze

if TYPE_CHECKING:
    from typing import Any, Final, Self


class Cache[K, V](Mapping[K, V]):
    '''Class for LRU caches.

       Presents a subset of the mutable mapping API and properties for
       querying cache metrics.

       This class is not safe against concurrent access. Callers must
       ensure appropriate locking themselves.'''
    __slots__ = (
        '__data',
        '__hits',
        '__maxsize',
        '__misses',
    )

    def __init__(self: Self, /, *, maxsize: int = 256) -> None:
        if (not isinstance(maxsize, int)) or maxsize < 1:
            raise ValueError('Max size must be a positive integer')

        self.__data: OrderedDict[K, V] = OrderedDict()
        self.__hits = 0
        self.__misses = 0
        self.__maxsize = maxsize

    def __contains__(self: Self, value: Any) -> bool:
        return deepfreeze(value) in self.__data

    def __len__(self: Self) -> int:
        return len(self.__data)

    def __iter__(self: Self) -> Iterator[K]:
        return iter(self.__data)

    def __getitem__(self: Self, key: K) -> V:
        k = deepfreeze(key)

        if k not in self.__data:
            self.__misses += 1
            raise KeyError

        ret = self.__data[k]
        self.__data.move_to_end(k, last=True)
        self.__hits += 1
        return ret

    def __setitem__(self: Self, key: K, value: V) -> None:
        k = deepfreeze(key)

        if k not in self.__data and len(self.__data) >= self.__maxsize:
            self.__data.popitem(last=False)

        self.__data[k] = value
        self.__data.move_to_end(k, last=True)

    def __delitem__(self: Self, key: K) -> None:
        k = deepfreeze(key)

        try:
            del self.__data[k]
        except KeyError:
            pass

    def clear(self: Self) -> None:
        self.__data.clear()
        self.__hits = 0
        self.__misses = 0

    @property
    def hits(self: Self) -> int:
        return self.__hits

    @property
    def misses(self: Self) -> int:
        return self.__misses

    @property
    def maxsize(self: Self) -> int:
        return self.__maxsize
