# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Advisory locks on files, shared between the threads and processes using them.

   Each FileLock opens its file separately, so locks held by different
   FileLock objects exclude each other whether they are in the same thread,
   other threads, or other processes.

   On POSIX systems, locks are taken with flock(). On Windows, msvcrt only
   provides exclusive locks on ranges of bytes, so there an exclusive lock
   covers the whole of a large range of the file, and a shared lock covers
   a single byte in that range chosen at random, so that shared locks only
   exclude exclusive ones.'''

from typing import TYPE_CHECKING, Protocol, cast
lazy import os
lazy import secrets
lazy import time

lazy from importlib import import_module

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType
    from typing import BinaryIO, Final, Self

# The range of bytes covered by exclusive locks on Windows. Shared locks use a single byte after the first in it.
_RANGE: Final = 1 << 30
# How many bytes a shared lock tries on Windows before concluding that an exclusive lock is held, as the byte it
# chose may be held by another shared lock instead.
_SHARED_ATTEMPTS: Final = 8
# How long to wait between attempts to take a lock with a timeout, or any lock on Windows, which cannot wait for one.
_RETRY_DELAY: Final = 0.01


class _Msvcrt(Protocol):
    '''The parts of the msvcrt module used for locking, which type checkers only know of on Windows.'''
    LK_NBLCK: int
    LK_UNLCK: int

    def locking(self: Self, fd: int, mode: int, nbytes: int, /) -> None: ...


def _windows() -> bool:
    '''Return whether locks are taken with msvcrt instead of flock().'''
    return os.name == 'nt'


def _msvcrt() -> _Msvcrt:
    return cast('_Msvcrt', import_module('msvcrt'))


class FileLock:
    '''An advisory lock on the file at `path`, which is created if it does not exist.

       Locks are exclusive unless `shared` is set, in which case they only
       exclude exclusive locks. Using the lock as a context manager waits
       to acquire it, and releases it at the end of the `with` block.'''
    __slots__ = ('__file', '__offset', '__path', '__shared', '__windows')

    def __init__(self: Self, path: Path, /, *, shared: bool = False) -> None:
        self.__path = path
        self.__shared = shared
        self.__file: BinaryIO | None = None
        self.__offset = 0
        # Whether the held lock was taken with msvcrt, so that it is released the same way.
        self.__windows = False

    @property
    def path(self: Self) -> Path:
        return self.__path

    @property
    def locked(self: Self) -> bool:
        '''Whether the lock is held.'''
        return self.__file is not None

    def acquire(self: Self, *, blocking: bool = True, timeout: float | None = None) -> bool:
        '''Acquire the lock, waiting for it if `blocking`, and return whether it was acquired.

           If `timeout` is given, the lock is tried repeatedly until it is
           acquired or that many seconds have passed. It is tried at least
           once. Raises ValueError if `timeout` is given without `blocking`,
           and RuntimeError if the lock is already held.'''
        if timeout is not None and not blocking:
            raise ValueError('A timeout requires a blocking acquire')

        if self.__file is not None:
            raise RuntimeError(f'The lock on {self.__path} is already held')

        file = open(self.__path, 'a+b')
        windows = _windows()
        deadline = None if timeout is None else time.monotonic() + timeout
        # The system cannot limit how long it waits for a lock, so the lock is polled instead if there is a timeout.
        wait = blocking and deadline is None

        try:
            while True:
                acquired = self.__lock_windows(file, wait) if windows else self.__lock_posix(file, wait)

                if acquired or deadline is None or (remaining := deadline - time.monotonic()) <= 0:
                    break

                time.sleep(min(_RETRY_DELAY, remaining))
        except BaseException:
            file.close()
            raise

        if acquired:
            self.__file = file
            self.__windows = windows
        else:
            file.close()

        return acquired

    def __lock_posix(self: Self, file: BinaryIO, blocking: bool) -> bool:
        import fcntl

        try:
            fcntl.flock(file.fileno(), (fcntl.LOCK_SH if self.__shared else fcntl.LOCK_EX) | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            return False

        return True

    def __lock_windows(self: Self, file: BinaryIO, blocking: bool) -> bool:
        msvcrt = _msvcrt()
        attempts = 0

        while True:
            self.__offset, length = (1 + secrets.randbelow(_RANGE - 1), 1) if self.__shared else (0, _RANGE)
            os.lseek(file.fileno(), self.__offset, os.SEEK_SET)

            try:
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, length)
            except OSError:
                attempts += 1

                if self.__shared and attempts < _SHARED_ATTEMPTS:
                    continue

                if not blocking:
                    return False

                attempts = 0
                time.sleep(_RETRY_DELAY)
            else:
                return True

    def release(self: Self) -> None:
        '''Release the lock. Releasing a lock that is not held does nothing.'''
        file = self.__file

        if file is None:
            return

        self.__file = None

        try:
            if self.__windows:
                self.__unlock_windows(file)
            else:
                self.__unlock_posix(file)
        finally:
            file.close()

    def abandon(self: Self) -> None:
        '''Forget the lock and close its file, without unlocking it. Abandoning a lock that is not held does nothing.

           This is for the child process after a fork. It inherits the open
           files of its parent, so release() would release the lock of the
           parent, while closing the file leaves it in place.'''
        file = self.__file
        self.__file = None

        if file is not None:
            file.close()

    @staticmethod
    def __unlock_posix(file: BinaryIO) -> None:
        import fcntl

        fcntl.flock(file.fileno(), fcntl.LOCK_UN)

    def __unlock_windows(self: Self, file: BinaryIO) -> None:
        msvcrt = _msvcrt()
        os.lseek(file.fileno(), self.__offset, os.SEEK_SET)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1 if self.__shared else _RANGE)

    def __enter__(self: Self) -> Self:
        self.acquire()
        return self

    def __exit__(self: Self, _exc_type: type[BaseException] | None, _exc: BaseException | None, _tb: TracebackType | None) -> None:
        self.release()


__all__: Final = (
    'FileLock',
)
