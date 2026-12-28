# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''A small thread-safe least-recently-used cache for loaded ROM database entries.'''

from typing import TYPE_CHECKING
lazy from collections import OrderedDict
lazy from threading import RLock

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable
    from typing import Final, Self


class LRUCache[K: Hashable, V]:
    '''A mapping of keys to loaded values that keeps at most `capacity` values, discarding the least recently used first.

       A `capacity` of None means values are never discarded.'''
    __slots__ = (
        '__capacity',
        '__data',
        '__lock',
    )

    def __init__(self: Self, capacity: int | None) -> None:
        if capacity is not None and capacity < 1:
            raise ValueError(f'LRU cache capacity must be at least 1, got {capacity}')

        self.__capacity = capacity
        self.__data: OrderedDict[K, V] = OrderedDict()
        self.__lock = RLock()

    @property
    def capacity(self: Self) -> int | None:
        '''The largest number of values kept, or None if there is no limit.'''
        return self.__capacity

    def __len__(self: Self) -> int:
        with self.__lock:
            return len(self.__data)

    def __contains__(self: Self, key: object) -> bool:
        with self.__lock:
            return key in self.__data

    def get(self: Self, key: K, load: Callable[[], V], /) -> V:
        '''Return the value for `key`, calling `load` to produce it if it is not cached, and mark it most recently used.'''
        with self.__lock:
            if key in self.__data:
                self.__data.move_to_end(key)
                return self.__data[key]

        value = load()

        with self.__lock:
            self.__data[key] = value
            self.__data.move_to_end(key)

            while self.__capacity is not None and len(self.__data) > self.__capacity:
                self.__data.popitem(last=False)

        return value

    def peek(self: Self, key: K, /) -> V | None:
        '''Return the value for `key` if it is cached, or else None, without marking it as used.'''
        with self.__lock:
            return self.__data.get(key)

    def clear(self: Self) -> None:
        '''Discard every cached value.'''
        with self.__lock:
            self.__data.clear()


__all__: Final = (
    'LRUCache',
)
