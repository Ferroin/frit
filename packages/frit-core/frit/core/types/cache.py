# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Thread-safe LRU caches and per-key locks for guarding cache entry construction.'''

import contextlib

from collections.abc import Callable, Iterator, Mapping
from enum import Enum
from typing import TYPE_CHECKING, cast, overload
lazy from collections import OrderedDict
lazy from threading import Condition, Lock, RLock, get_ident

lazy from .frozen import deepfreeze

if TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Any, Self


class _Missing(Enum):
    '''Marker for keys that are not in a cache, as None may be cached.'''
    MISSING = 0


class KeyedLock[K]:
    '''A set of re-entrant locks identified by key.

       Each key can be held by one thread at a time. The thread holding a
       key can acquire it again, and the key is released once it has
       been released as many times as it was acquired. Other threads
       acquiring a held key wait until it is released.'''
    __slots__ = (
        '__condition',
        '__owners',
    )

    def __init__(self: Self) -> None:
        self.__condition = Condition(Lock())
        self.__owners: dict[K, tuple[int, int]] = dict()

    def acquire(self: Self, key: K) -> None:
        '''Acquire the given key, waiting while another thread holds it.'''
        me = get_ident()

        with self.__condition:
            self.__condition.wait_for(lambda: self.__owners.get(key, (me, 0))[0] == me)
            count = self.__owners.get(key, (me, 0))[1]
            self.__owners[key] = (me, count + 1)

    def release(self: Self, key: K) -> None:
        '''Release the given key once.

           Raises RuntimeError if the calling thread does not hold the key.'''
        with self.__condition:
            owner, count = self.__owners.get(key, (None, 0))

            if owner != get_ident():
                raise RuntimeError('Cannot release a key held by another thread or not held at all')

            if count > 1:
                self.__owners[key] = (owner, count - 1)
            else:
                del self.__owners[key]
                self.__condition.notify_all()

    @contextlib.contextmanager
    def hold(self: Self, key: K) -> Generator[None, None, None]:
        '''Context manager that holds the given key for the duration of the block.'''
        self.acquire(key)

        try:
            yield
        finally:
            self.release(key)


class Cache[K, V](Mapping[K, V]):
    '''Class for LRU caches.

       Presents a subset of the mutable mapping API and properties for
       querying cache metrics.

       If on_evict is specified, it is called with the key and value of
       each entry that leaves the cache, whether because it was the least
       recently used entry when a new one was added, because it was
       deleted, because it was replaced by a different value, or because
       the cache was cleared. It is called after the entry has been
       removed, without holding the internal lock of the cache.

       As with other mappings, deleting a key that is not in the cache
       raises KeyError.

       All operations are safe for concurrent use from multiple threads.
       Iteration covers a snapshot of the keys taken when iteration
       starts.'''
    __slots__ = (
        '__data',
        '__hits',
        '__lock',
        '__maxsize',
        '__misses',
        '__on_evict',
    )

    def __init__(self: Self, /, *, maxsize: int = 256, on_evict: Callable[[K, V], None] | None = None) -> None:
        if (not isinstance(maxsize, int)) or maxsize < 1:
            raise ValueError('Max size must be a positive integer')

        self.__data: OrderedDict[K, V] = OrderedDict()
        self.__hits = 0
        self.__lock = RLock()
        self.__misses = 0
        self.__maxsize = maxsize
        self.__on_evict = on_evict

    def __evicted(self: Self, entries: tuple[tuple[K, V], ...]) -> None:
        if self.__on_evict is not None:
            for key, value in entries:
                self.__on_evict(key, value)

    def __contains__(self: Self, value: Any) -> bool:
        k = deepfreeze(value)

        with self.__lock:
            return k in self.__data

    def __len__(self: Self) -> int:
        with self.__lock:
            return len(self.__data)

    def __iter__(self: Self) -> Iterator[K]:
        with self.__lock:
            return iter(tuple(self.__data))

    def __lookup(self: Self, key: K) -> V | _Missing:
        '''Look up a key, counting the hit or miss, and marking the entry as the most recently used if found.'''
        k = cast(K, deepfreeze(key))

        with self.__lock:
            ret = self.__data.get(k, _Missing.MISSING)

            if ret is _Missing.MISSING:
                self.__misses += 1
            else:
                self.__data.move_to_end(k, last=True)
                self.__hits += 1

            return ret

    def __getitem__(self: Self, key: K) -> V:
        ret = self.__lookup(key)

        if ret is _Missing.MISSING:
            raise KeyError

        return ret

    @overload
    def get(self: Self, key: K, /) -> V | None: ...

    @overload
    def get(self: Self, key: K, default: V, /) -> V: ...

    @overload
    def get[D](self: Self, key: K, default: D, /) -> V | D: ...

    def get[D](self: Self, key: K, default: D | None = None, /) -> V | D | None:
        '''Return the value for a key, or `default` if it is not in the cache.

           This counts hits and misses, and marks the entry as the most
           recently used, as indexing does. It is overridden from Mapping,
           which looks the key up by indexing, so that misses do not
           raise and catch a KeyError.'''
        ret = self.__lookup(key)
        return default if ret is _Missing.MISSING else ret

    def __setitem__(self: Self, key: K, value: V) -> None:
        k = cast(K, deepfreeze(key))
        evicted: tuple[tuple[K, V], ...] = ()

        with self.__lock:
            if k in self.__data:
                old = self.__data[k]

                if old is not value:
                    evicted = ((k, old),)
            elif len(self.__data) >= self.__maxsize:
                evicted = (self.__data.popitem(last=False),)

            self.__data[k] = value
            self.__data.move_to_end(k, last=True)

        self.__evicted(evicted)

    def __delitem__(self: Self, key: K) -> None:
        k = cast(K, deepfreeze(key))

        with self.__lock:
            if k not in self.__data:
                raise KeyError(key)

            evicted = ((k, self.__data.pop(k)),)

        self.__evicted(evicted)

    def clear(self: Self) -> None:
        with self.__lock:
            evicted = tuple(self.__data.items())
            self.__data.clear()
            self.__hits = 0
            self.__misses = 0

        self.__evicted(evicted)

    @property
    def hits(self: Self) -> int:
        with self.__lock:
            return self.__hits

    @property
    def misses(self: Self) -> int:
        with self.__lock:
            return self.__misses

    @property
    def maxsize(self: Self) -> int:
        return self.__maxsize
