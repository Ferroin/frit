# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.threads'''

from typing import TYPE_CHECKING
lazy import errno

lazy from threading import Barrier
lazy from typing import cast

import pytest

lazy from frit.core.threads import ThreadReservation, get_max_threads, map_parallel, reserve_threads, set_max_threads
lazy from frit.core.util import note_read_errors, record_path_dependency, track_path_dependencies, track_read_errors

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path


def test_default(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without a limit, one thread MUST be allowed per usable CPU, and at least one if that is unknown.'''
    set_max_threads(None)
    monkeypatch.setattr('os.process_cpu_count', lambda: 6)
    assert get_max_threads() == 6
    monkeypatch.setattr('os.process_cpu_count', lambda: None)
    assert get_max_threads() == 1


def test_limit() -> None:
    '''A configured limit MUST be returned as it is, and removed again by None.'''
    try:
        set_max_threads(3)
        assert get_max_threads() == 3
    finally:
        set_max_threads(None)


@pytest.mark.parametrize('value', (0, -1, True, 2.0, '2'))
def test_invalid(value: object) -> None:
    '''Limits other than None and positive integers MUST be rejected.'''
    with pytest.raises(ValueError):
        set_max_threads(cast('int', value))


def test_concurrent_get_set() -> None:
    '''get_max_threads() MUST always return a positive int while set_max_threads() toggles between int and None.'''
    from threading import Barrier, Event, Thread

    stop = Event()
    barrier = Barrier(3)
    errors: list[BaseException] = []

    def writer() -> None:
        barrier.wait()
        try:
            for _ in range(500):
                set_max_threads(2)
                set_max_threads(None)
        except BaseException as exc:
            errors.append(exc)
        finally:
            set_max_threads(None)
            stop.set()

    def reader() -> None:
        barrier.wait()
        try:
            while not stop.is_set():
                val = get_max_threads()
                assert isinstance(val, int) and val >= 1
        except BaseException as exc:
            errors.append(exc)

    threads = [Thread(target=writer), Thread(target=reader), Thread(target=reader)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []


@pytest.fixture
def four_threads() -> Generator[None, None, None]:
    '''Limit the process to four threads, so that three may be reserved.'''
    set_max_threads(4)

    try:
        yield
    finally:
        set_max_threads(None)


def test_reserve_threads_shares_limit(four_threads: None) -> None:
    '''Reservations held at once MUST NOT exceed one less than the limit, and released threads MUST be reservable again.'''
    first = reserve_threads(2)
    assert isinstance(first, ThreadReservation)
    assert first.count == 2

    with reserve_threads(5) as second:
        assert second.count == 1
        assert reserve_threads(1).count == 0

    assert second.count == 0
    first.release()
    first.release()
    assert first.count == 0

    with reserve_threads(5) as third:
        assert third.count == 3


@pytest.mark.parametrize('wanted', (0, -3))
def test_reserve_threads_none_wanted(four_threads: None, wanted: int) -> None:
    '''Asking for no threads, or a negative number, MUST reserve none.'''
    with reserve_threads(wanted) as reservation:
        assert reservation.count == 0

    with reserve_threads(3) as reservation:
        assert reservation.count == 3


def test_reserve_threads_after_lowering_limit(four_threads: None) -> None:
    '''Lowering the limit below the reserved threads MUST keep them reserved, and stop others from being reserved until enough are released.'''
    held = reserve_threads(3)
    set_max_threads(2)

    assert held.count == 3
    assert reserve_threads(1).count == 0
    held.release()

    with reserve_threads(3) as reservation:
        assert reservation.count == 1


def test_map_parallel_order_and_threads() -> None:
    '''map_parallel() MUST return the results in order, run the calls at once on reserved threads, and release them.'''
    from threading import Barrier, current_thread

    barrier = Barrier(3, timeout=10)
    names: list[str] = []

    def call(value: int) -> int:
        names.append(current_thread().name)
        barrier.wait()
        return value * 2

    try:
        set_max_threads(3)
        assert map_parallel(call, (1, 2, 3), name='frit-test') == (2, 4, 6)
        assert sum(name.startswith('frit-test') for name in names) == 2
        with reserve_threads(2) as reservation:
            assert reservation.count == 2
    finally:
        set_max_threads(None)


def test_map_parallel_without_threads() -> None:
    '''map_parallel() MUST make every call on the calling thread when no threads can be reserved.'''
    from threading import current_thread

    caller = current_thread()
    threads: list[object] = []

    def call(value: str) -> str:
        threads.append(current_thread())
        return value.upper()

    try:
        set_max_threads(1)
        assert map_parallel(call, iter(('a', 'b'))) == ('A', 'B')
        assert map_parallel(call, ()) == ()
    finally:
        set_max_threads(None)

    assert threads == [caller, caller]


@pytest.mark.parametrize('limit', (1, 4))
def test_map_parallel_errors(limit: int) -> None:
    '''map_parallel() MUST make every call even when some raise, then raise the first exception in the order of the items.'''
    called: list[int] = []

    def call(value: int) -> int:
        called.append(value)
        if value % 2:
            raise ValueError(str(value))
        return value

    try:
        set_max_threads(limit)
        with pytest.raises(ValueError, match='^1$'):
            map_parallel(call, range(4))
    finally:
        set_max_threads(None)

    assert sorted(called) == [0, 1, 2, 3]


def test_map_parallel_context(tmp_path: Path) -> None:
    '''What calls made by map_parallel() on other threads record MUST be seen by the caller.'''
    barrier = Barrier(2)

    def call(name: str) -> None:
        # Both threads have to take part.
        barrier.wait(5)
        record_path_dependency(tmp_path / name)
        try:
            with note_read_errors():
                raise OSError(errno.EIO if name == 'b' else errno.ENOENT, 'failed')
        except OSError:
            pass

    try:
        set_max_threads(2)
        with track_path_dependencies() as dependencies, track_read_errors() as errors:
            map_parallel(call, ('a', 'b'))
    finally:
        set_max_threads(None)

    assert {path.name for path, _ in dependencies} == {'a', 'b'}
    assert errors.found
