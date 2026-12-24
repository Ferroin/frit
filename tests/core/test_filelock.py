# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.filelock, with flock() and with the byte-range locks of msvcrt emulated by FakeMsvcrt.'''

import os
import subprocess
import sys

from typing import TYPE_CHECKING

import pytest

lazy import frit.core.filelock as export_module

lazy from frit.core.filelock import FileLock

if TYPE_CHECKING:
    from pathlib import Path
    from typing import BinaryIO

    from ..conftest import FakeMsvcrt


def _held(lock: FileLock) -> bool:
    '''Return whether a lock is held, without type checkers assuming that it does not change between calls.'''
    return lock.locked


@pytest.fixture(params=('posix', 'windows'))
def backend(request: pytest.FixtureRequest) -> str:
    '''Run a test with locks taken by flock(), and again as on Windows.'''
    if request.param == 'windows':
        request.getfixturevalue('fake_windows')

    return str(request.param)


def test_exclusive_and_shared(backend: str, tmp_path: Path) -> None:
    '''Exclusive locks MUST exclude all others, and shared locks MUST only exclude exclusive ones.'''
    path = tmp_path / 'file.lock'
    first = FileLock(path)
    assert first.path == path
    assert not _held(FileLock(path))

    assert first.acquire(blocking=False)
    assert _held(first)
    assert path.exists()
    assert not FileLock(path).acquire(blocking=False)
    assert not FileLock(path, shared=True).acquire(blocking=False)
    first.release()
    assert not _held(first)

    readers = [FileLock(path, shared=True) for _ in range(3)]
    assert all(reader.acquire(blocking=False) for reader in readers)
    assert not FileLock(path).acquire(blocking=False)

    for reader in readers:
        reader.release()

    with FileLock(path) as held:
        assert _held(held)

    assert not _held(held)


def test_release_and_reacquire(backend: str, tmp_path: Path) -> None:
    '''Releasing a lock that is not held MUST do nothing, and acquiring a held lock MUST raise RuntimeError.'''
    lock = FileLock(tmp_path / 'file.lock', shared=True)
    lock.release()
    lock.acquire()

    with pytest.raises(RuntimeError, match='already held'):
        lock.acquire()

    lock.release()
    lock.release()
    assert lock.acquire(blocking=False)
    lock.release()


@pytest.mark.parametrize('shared', (False, True))
def test_blocking_waits(backend: str, tmp_path: Path, shared: bool) -> None:
    '''A blocking acquire MUST wait until a conflicting lock is released.'''
    from threading import Event, Thread

    path = tmp_path / 'file.lock'
    holder = FileLock(path)
    holder.acquire()
    acquired = Event()

    def waiter() -> None:
        with FileLock(path, shared=shared):
            acquired.set()

    thread = Thread(target=waiter)
    thread.start()
    assert not acquired.wait(timeout=0.1)
    holder.release()
    thread.join(timeout=5.0)
    assert acquired.is_set()


@pytest.mark.parametrize('shared', (False, True))
def test_timeout(backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shared: bool) -> None:
    '''An acquire with a timeout MUST try the lock until it is free or the time is over.'''
    path = tmp_path / 'file.lock'
    holder = FileLock(path)
    holder.acquire()
    lock = FileLock(path, shared=shared)
    now = 100.0
    release_at = 100.05
    pauses: list[float] = []

    def sleep(seconds: float) -> None:
        nonlocal now
        pauses.append(seconds)
        now += seconds
        if now >= release_at:
            holder.release()

    monkeypatch.setattr(export_module.time, 'monotonic', lambda: now)
    monkeypatch.setattr(export_module.time, 'sleep', sleep)

    # The lock stays held, so the last pause ends when the time is over.
    assert not lock.acquire(timeout=0.025)
    assert not _held(lock)
    assert pauses == pytest.approx([0.01, 0.01, 0.005])
    # It is tried once even without any time.
    assert not lock.acquire(timeout=0)
    assert len(pauses) == 3
    # It is released during the wait.
    assert lock.acquire(timeout=5)
    assert 100.05 <= now < 100.07
    lock.release()
    # It is free.
    pauses.clear()
    assert lock.acquire(timeout=0)
    assert pauses == []
    lock.release()


def test_timeout_without_blocking(tmp_path: Path) -> None:
    '''A timeout without waiting makes no sense, so it MUST be refused.'''
    lock = FileLock(tmp_path / 'file.lock')
    with pytest.raises(ValueError, match='requires a blocking acquire'):
        lock.acquire(blocking=False, timeout=1)
    assert not _held(lock)


def test_abandon(backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''abandon() MUST close the file without unlocking it, and do nothing if the lock is not held.'''
    lock = FileLock(tmp_path / 'file.lock')
    lock.abandon()
    lock.acquire()
    file = getattr(lock, '_FileLock__file')

    def unexpected(*args: object) -> None:
        pytest.fail('The lock was released')

    monkeypatch.setattr(FileLock, '_FileLock__unlock_posix', unexpected)
    monkeypatch.setattr(FileLock, '_FileLock__unlock_windows', unexpected)
    lock.abandon()
    assert not _held(lock)
    assert file.closed
    lock.release()


@pytest.mark.skipif(not hasattr(os, 'fork'), reason='requires os.fork()')
def test_abandon_after_fork(tmp_path: Path) -> None:
    '''A lock that a child process abandons after a fork MUST stay held by its parent.'''
    script = '''
import os, sys
from pathlib import Path
from frit.core.filelock import FileLock
path = Path(sys.argv[1])
lock = FileLock(path)
lock.acquire()
child = os.fork()
if child == 0:
    lock.abandon()
    os._exit(lock.locked)
assert os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 0
assert not FileLock(path).acquire(blocking=False)
lock.release()
assert FileLock(path).acquire(blocking=False)
'''
    process = subprocess.run([sys.executable, '-c', script, str(tmp_path / 'file.lock')], capture_output=True, text=True, timeout=25)
    assert process.returncode == 0, process.stderr


def test_failed_lock_closes_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A lock that fails with an error MUST NOT be held, and MUST NOT keep its file open.'''
    files: list[BinaryIO] = []

    def broken(self: FileLock, file: BinaryIO, blocking: bool) -> bool:
        files.append(file)
        raise OSError('lock failed')

    monkeypatch.setattr(FileLock, '_FileLock__lock_posix', broken)
    monkeypatch.setattr(FileLock, '_FileLock__lock_windows', broken)
    lock = FileLock(tmp_path / 'file.lock')

    with pytest.raises(OSError, match='lock failed'):
        lock.acquire()

    assert not _held(lock)
    assert len(files) == 1 and files[0].closed


@pytest.mark.parametrize('windows_first', (False, True))
@pytest.mark.usefixtures('posix_locks')
def test_release_as_acquired(fake_windows: FakeMsvcrt, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, windows_first: bool) -> None:
    '''A lock MUST be released the way it was taken, even if a lock taken afterwards would be taken differently.

       Locks may be released by finalizers that run during unrelated code, such as tests emulating the other platform.'''
    monkeypatch.setattr(export_module, '_windows', lambda: windows_first)
    lock = FileLock(tmp_path / 'file.lock')
    assert lock.acquire(blocking=False)
    monkeypatch.setattr(export_module, '_windows', lambda: not windows_first)
    lock.release()
    assert not _held(lock)
    assert all(not ranges for ranges in fake_windows.ranges.values())
    # Locks taken either way MUST still be available afterwards.
    for windows in (False, True):
        monkeypatch.setattr(export_module, '_windows', lambda windows=windows: windows)
        with FileLock(tmp_path / 'file.lock') as other:
            assert other.locked


def test_windows_shared_collisions(fake_windows: FakeMsvcrt, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''On Windows, a shared lock MUST try other bytes when one is held by another shared lock.'''
    offsets = iter((5, 5, 7))
    monkeypatch.setattr(export_module.secrets, 'randbelow', lambda _: next(offsets) - 1)
    path = tmp_path / 'file.lock'
    first = FileLock(path, shared=True)
    second = FileLock(path, shared=True)

    assert first.acquire(blocking=False)
    assert second.acquire(blocking=False)
    assert sorted(start for start, _, _ in next(iter(fake_windows.ranges.values()))) == [5, 7]
    first.release()
    second.release()
    assert next(iter(fake_windows.ranges.values())) == []


def test_windows_shared_against_exclusive(fake_windows: FakeMsvcrt, tmp_path: Path) -> None:
    '''On Windows, a shared lock MUST give up without waiting when an exclusive lock covers every byte it tries.'''
    path = tmp_path / 'file.lock'

    with FileLock(path):
        assert not FileLock(path, shared=True).acquire(blocking=False)


def test_msvcrt_module(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The msvcrt module MUST be imported only when locks are taken as on Windows.'''
    import sys

    marker = object()
    monkeypatch.setitem(sys.modules, 'msvcrt', marker)
    assert export_module._msvcrt() is marker
