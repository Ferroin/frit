# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Process-wide limit on the number of threads used for parallel processing.

   Code in frit that processes data in parallel MUST NOT use more threads
   than `get_max_threads()` returns, counting the calling thread. Frontends
   set the limit from their configuration with `set_max_threads()`.
'''

from typing import TYPE_CHECKING
lazy import os

if TYPE_CHECKING:
    from typing import Final

_MAX_THREADS: int | None = None


def set_max_threads(count: int | None) -> None:
    '''Set the largest number of threads used for parallel processing.

       `None` removes the limit, so that one thread is used for each CPU
       the process may run on. Other values MUST be positive.'''
    global _MAX_THREADS

    if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count < 1):
        raise ValueError('The maximum number of threads must be a positive integer or None')

    _MAX_THREADS = count


def get_max_threads() -> int:
    '''Return the largest number of threads that may be used for parallel processing, which is at least 1.'''
    limit = _MAX_THREADS
    return limit if limit is not None else os.process_cpu_count() or 1


__all__: Final = (
    'get_max_threads',
    'set_max_threads',
)
