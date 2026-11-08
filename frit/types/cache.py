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
from collections.abc import Callable, Iterator, Mapping
from typing import TYPE_CHECKING

from frozendict import deepfreeze

if TYPE_CHECKING:
    from typing import Any, Final, Self


class Cache[K, V](Mapping[K, V]):
    '''Class for LRU caches.

       Presents a subset of the mutable mapping API and properties for
       querying cache metrics.

       If on_evict is specified, it is called with the key and value of
       each entry that leaves the cache, whether because it was the least
       recently used entry when a new one was added, because it was
       deleted, because it was replaced by a different value, or because
       the cache was cleared. It is called after the entry has been
       removed.

       This class is not safe against concurrent access. Callers must
       ensure appropriate locking themselves.'''
    __slots__ = (
        '__data',
        '__hits',
        '__maxsize',
        '__misses',
        '__on_evict',
    )

    def __init__(self: Self, /, *, maxsize: int = 256, on_evict: Callable[[K, V], None] | None = None) -> None:
        if (not isinstance(maxsize, int)) or maxsize < 1:
            raise ValueError('Max size must be a positive integer')

        self.__data: OrderedDict[K, V] = OrderedDict()
        self.__hits = 0
        self.__misses = 0
        self.__maxsize = maxsize
        self.__on_evict = on_evict

    def __evicted(self: Self, key: K, value: V) -> None:
        if self.__on_evict is not None:
            self.__on_evict(key, value)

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

        if k in self.__data:
            old = self.__data[k]
            self.__data[k] = value
            self.__data.move_to_end(k, last=True)

            if old is not value:
                self.__evicted(k, old)

            return

        evicted = self.__data.popitem(last=False) if len(self.__data) >= self.__maxsize else None
        self.__data[k] = value

        if evicted is not None:
            self.__evicted(*evicted)

    def __delitem__(self: Self, key: K) -> None:
        k = deepfreeze(key)

        try:
            value = self.__data.pop(k)
        except KeyError:
            return

        self.__evicted(k, value)

    def clear(self: Self) -> None:
        entries = tuple(self.__data.items())
        self.__data.clear()
        self.__hits = 0
        self.__misses = 0

        for key, value in entries:
            self.__evicted(key, value)

    @property
    def hits(self: Self) -> int:
        return self.__hits

    @property
    def misses(self: Self) -> int:
        return self.__misses

    @property
    def maxsize(self: Self) -> int:
        return self.__maxsize
