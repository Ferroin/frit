# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.types.cache'''

lazy import contextlib

lazy from collections.abc import Hashable
lazy from concurrent.futures import ThreadPoolExecutor
lazy from threading import Barrier, Event, Lock, Thread
lazy from typing import cast

import pytest

lazy from frit.core.types.cache import Cache, KeyedLock


@pytest.mark.parametrize('v', (
    None,
    0,
    -10,
    1.0,
    '30',
))
def test_cache_maxsize_rejection(v: object) -> None:
    '''Test that only a positive integer is supported for maxsize.'''
    with pytest.raises(ValueError):
        Cache(maxsize=cast(int, v))


def test_cache_membership() -> None:
    '''Test membership checks for Cache objects.'''
    cache = Cache[int, int]()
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
    cache = Cache[int, int]()

    assert len(cache) == 0

    cache[0] = 2
    cache[1] = 3

    assert len(cache) == 2

    del cache[0]

    assert len(cache) == 1


def test_cache_iter() -> None:
    '''Test that iteration of Cache objects works.'''
    cache = Cache[int, int]()
    cache[0] = 2
    cache[1] = 3

    keys = tuple(cache)

    assert keys == (0, 1)


def test_cache_lookup() -> None:
    '''Test that item lookups in Cache objects work.'''
    cache = Cache[int, int]()

    cache[0] = 2
    cache[1] = 3

    assert cache[0] == 2
    assert cache[1] == 3

    with pytest.raises(KeyError):
        cache[2]

    del cache[0]

    with pytest.raises(KeyError):
        cache[0]


@pytest.mark.parametrize('key', (0, 'missing', (1, 2)))
def test_cache_del_missing(key: Hashable) -> None:
    '''Deleting a missing key MUST raise KeyError, as for any mutable mapping, without evicting anything.'''
    evicted: list[tuple[Hashable, int]] = []
    cache = Cache[Hashable, int](on_evict=lambda k, v: evicted.append((k, v)))
    reference: dict[Hashable, int] = {}

    for mapping in (cache, reference):
        mapping[1] = 3

    for mapping in (cache, reference):
        with pytest.raises(KeyError) as error:
            del mapping[key]

        assert error.value.args == (key,)

    assert evicted == []
    assert dict(cache) == reference == {1: 3}

    del cache[1]
    del reference[1]

    for mapping in (cache, reference):
        with pytest.raises(KeyError):
            del mapping[1]

    assert evicted == [(1, 3)]


def test_cache_clear() -> None:
    '''Test that clearing a Cache object works correctly.'''
    cache = Cache[int, int]()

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
    cache = Cache[int, int](maxsize=32)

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



def test_cache_get() -> None:
    '''get() MUST return the value or the default, counting hits and misses as indexing does, without raising KeyError.'''
    cache = Cache[str, int | None](maxsize=4)
    cache['a'] = 1
    cache['none'] = None
    marker = object()

    assert cache.get('a') == 1
    assert cache.get('a', 5) == 1
    assert cache.get('none', marker) is None
    assert cache.get('b') is None
    assert cache.get('b', 5) == 5
    assert cache.get('b', marker) is marker
    assert cache.get(cast('str', ['a'])) is None
    assert cache.hits == 3
    assert cache.misses == 4


def test_cache_get_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    '''get() MUST NOT look keys up by indexing, which raises KeyError for every miss.'''
    cache = Cache[int, int]()
    cache[0] = 1

    def fail(self: Cache[int, int], key: int) -> int:
        raise AssertionError('get() used indexing')

    monkeypatch.setattr(Cache, '__getitem__', fail)
    assert cache.get(0) == 1
    assert cache.get(1) is None


def test_cache_get_lru() -> None:
    '''get() MUST mark the entry it finds as the most recently used.'''
    cache = Cache[int, int](maxsize=2)
    cache[0] = 1
    cache[1] = 2

    assert cache.get(0) == 1

    cache[2] = 3

    assert 0 in cache
    assert 1 not in cache

def test_cache_lru() -> None:
    '''Test LRU behavior of Cache objects.'''
    cache = Cache[int, int](maxsize=4)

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


def test_cache_on_evict() -> None:
    '''The eviction callback MUST be called once for each entry that leaves the cache, after it has been removed.'''
    evicted: list[tuple[str, object]] = []
    cache: Cache[str, object] = Cache(maxsize=2, on_evict=lambda k, v: evicted.append((k, v)))
    first, second, third, replacement = object(), object(), object(), object()

    cache['a'] = first
    cache['b'] = second
    cache['a'] = first
    assert evicted == []

    cache['c'] = third
    assert evicted == [('b', second)]
    assert 'b' not in cache

    cache['a'] = replacement
    assert evicted[-1] == ('a', first)
    assert cache['a'] is replacement

    del cache['c']
    with pytest.raises(KeyError):
        del cache['c']
    assert evicted[-1] == ('c', third)
    assert len(evicted) == 3

    cache.clear()
    assert evicted[-1] == ('a', replacement)
    assert len(evicted) == 4
    assert len(cache) == 0


def test_cache_none_values() -> None:
    '''Replacing a stored None value MUST report the replaced entry.'''
    evicted: list[tuple[str, int | None]] = []
    cache: Cache[str, int | None] = Cache(maxsize=2, on_evict=lambda k, v: evicted.append((k, v)))
    cache['a'] = None
    cache['a'] = 1
    assert evicted == [('a', None)]


def test_cache_concurrent() -> None:
    '''Concurrent mixed operations MUST keep the cache consistent.'''
    evicted: list[int] = []
    evicted_lock = Lock()

    def on_evict(_key: int, value: int) -> None:
        with evicted_lock:
            evicted.append(value)

    cache: Cache[int, int] = Cache(maxsize=8, on_evict=on_evict)
    workers = 8
    rounds = 2000
    barrier = Barrier(workers)

    def worker(seed: int) -> int:
        barrier.wait()
        reads = 0

        for idx in range(rounds):
            key = (seed * 7 + idx) % 24
            cache[key] = seed * rounds + idx
            cache.get((key + 3) % 24)
            reads += 1

            if idx % 5 == 0:
                # Other threads may already have removed the key.
                with contextlib.suppress(KeyError):
                    del cache[(key + 11) % 24]

            if idx % 50 == 0:
                tuple(cache)

            assert len(cache) <= cache.maxsize

        return reads

    with ThreadPoolExecutor(max_workers=workers) as executor:
        reads = sum(executor.map(worker, range(workers)))

    assert cache.hits + cache.misses == reads
    stored = workers * rounds
    remaining = tuple(cache[k] for k in tuple(cache))
    assert len(evicted) + len(remaining) == stored
    assert len(set(evicted) | set(remaining)) == stored


def test_cache_callback_unlocked() -> None:
    '''The eviction callback MUST run without the cache lock held, so other threads can use the cache meanwhile.'''
    def on_evict(_key: str, _value: int) -> None:
        thread = Thread(target=lambda: cache.__setitem__('other', 3))
        thread.start()
        thread.join(5)
        assert not thread.is_alive()

    cache: Cache[str, int] = Cache(maxsize=1, on_evict=on_evict)
    cache['a'] = 1
    cache['b'] = 2
    assert 'other' in cache


def test_keyed_lock_reentrant() -> None:
    '''The holding thread MUST be able to re-acquire a key, which is released only after matching releases.'''
    lock: KeyedLock[str] = KeyedLock()
    acquired = Event()

    def other() -> None:
        with lock.hold('key'):
            acquired.set()

    with lock.hold('key'):
        with lock.hold('key'):
            thread = Thread(target=other, daemon=True)
            thread.start()

        assert not acquired.wait(0.1)

    assert acquired.wait(5)
    thread.join(5)


def test_keyed_lock_independent_keys() -> None:
    '''Different keys MUST NOT block each other.'''
    lock: KeyedLock[str] = KeyedLock()
    done = Event()

    def other() -> None:
        with lock.hold('second'):
            done.set()

    with lock.hold('first'):
        Thread(target=other, daemon=True).start()
        assert done.wait(5)


def test_keyed_lock_exception() -> None:
    '''An exception MUST release the key.'''
    lock: KeyedLock[str] = KeyedLock()

    with pytest.raises(ValueError):
        with lock.hold('key'):
            raise ValueError('failure')

    done = Event()

    def other() -> None:
        lock.acquire('key')
        done.set()

    Thread(target=other, daemon=True).start()
    assert done.wait(5)


def test_keyed_lock_foreign_release() -> None:
    '''Releasing a key that the calling thread does not hold MUST raise RuntimeError.'''
    lock: KeyedLock[str] = KeyedLock()

    with pytest.raises(RuntimeError):
        lock.release('key')

    held = Event()
    finish = Event()

    def holder() -> None:
        with lock.hold('key'):
            held.set()
            finish.wait(5)

    thread = Thread(target=holder, daemon=True)
    thread.start()
    assert held.wait(5)

    try:
        with pytest.raises(RuntimeError):
            lock.release('key')
    finally:
        finish.set()
        thread.join(5)
