# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Process-wide limit on the number of threads used for parallel processing.

   Code in frit that processes data in parallel MUST NOT use more threads
   than `get_max_threads()` returns, counting the calling thread. Frontends
   set the limit from their configuration with `set_max_threads()`.

   Threads used in addition to the calling thread MUST be reserved with
   `reserve_threads()` for as long as they are used. The limit then also
   holds when several threads, such as those handling the requests of a
   server, process data in parallel at once: the additional threads they
   use together never exceed one less than the limit, instead of each of
   them using the limit in full.
'''

from threading import Lock
from typing import TYPE_CHECKING
lazy import os

lazy from concurrent.futures import ThreadPoolExecutor
lazy from contextvars import copy_context

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from types import TracebackType
    from typing import Final, Self

_MAX_THREADS: int | None = None
_RESERVED = 0
_RESERVED_LOCK: Final = Lock()


def set_max_threads(count: int | None) -> None:
    '''Set the largest number of threads used for parallel processing.

       `None` removes the limit, so that one thread is used for each CPU
       the process may run on. Other values MUST be positive. Threads that
       are already reserved stay reserved, and lowering the limit below the
       number that are only stops new ones from being reserved until enough
       are released.'''
    global _MAX_THREADS

    if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count < 1):
        raise ValueError('The maximum number of threads must be a positive integer or None')

    _MAX_THREADS = count


def get_max_threads() -> int:
    '''Return the largest number of threads that may be used for parallel processing, which is at least 1.'''
    limit = _MAX_THREADS
    return limit if limit is not None else os.process_cpu_count() or 1


class ThreadReservation:
    '''Threads reserved by `reserve_threads()` in addition to the calling thread.

       The threads are returned by `release()`, or when a `with` block
       using the reservation ends. Releasing a reservation more than once
       does nothing.'''
    __slots__ = ('__count',)

    def __init__(self: Self, count: int) -> None:
        self.__count = count

    @property
    def count(self: Self) -> int:
        '''The number of threads reserved, which is 0 once they are released.'''
        return self.__count

    def release(self: Self) -> None:
        '''Return the reserved threads, so that other callers can reserve them.'''
        global _RESERVED

        with _RESERVED_LOCK:
            _RESERVED -= self.__count
            self.__count = 0

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, _exc_type: type[BaseException] | None, _exc: BaseException | None, _tb: TracebackType | None) -> None:
        self.release()


def reserve_threads(wanted: int) -> ThreadReservation:
    '''Reserve up to `wanted` threads in addition to the calling thread, without waiting for any.

       Fewer threads are reserved when other callers hold the rest of the
       `get_max_threads() - 1` that may be reserved at once, and none when
       they hold all of them. The caller MUST then use only the threads it
       got, doing all of the work on the calling thread if it got none.'''
    global _RESERVED

    with _RESERVED_LOCK:
        count = max(0, min(wanted, get_max_threads() - 1 - _RESERVED))
        _RESERVED += count

    return ThreadReservation(count)


def map_parallel[T, R](function: Callable[[T], R], items: Iterable[T], /, *, name: str = 'frit-worker') -> tuple[R, ...]:
    '''Call `function` with each of `items` in parallel and return the results in the order of `items`.

       The calling thread does part of the work, and up to one thread less
       than the number of items is reserved with `reserve_threads()` for
       the rest, so the calls are made one after another on the calling
       thread when none can be reserved. `name` prefixes the names of the
       threads, which run in copies of the current context, so what the
       calls record for frit.core.util.track_path_dependencies() and
       frit.core.util.track_read_errors() is not lost. Every call is made even if some raise; the exception raised
       by the first of them in the order of `items` is then raised again.'''
    values = tuple(items)
    results: dict[int, R] = {}
    errors: dict[int, BaseException] = {}
    lock = Lock()
    pending = iter(range(len(values)))

    def work() -> None:
        while True:
            with lock:
                index = next(pending, None)

            if index is None:
                return

            try:
                results[index] = function(values[index])
            except BaseException as exc:
                errors[index] = exc

    with reserve_threads(len(values) - 1) as reservation:
        if reservation.count:
            with ThreadPoolExecutor(max_workers=reservation.count, thread_name_prefix=name) as executor:
                workers = tuple(executor.submit(copy_context().run, work) for _ in range(reservation.count))
                work()

                for worker in workers:
                    worker.result()
        else:
            work()

    if errors:
        raise errors[min(errors)]

    return tuple(results[index] for index in range(len(values)))


__all__: Final = (
    'ThreadReservation',
    'get_max_threads',
    'map_parallel',
    'reserve_threads',
    'set_max_threads',
)
