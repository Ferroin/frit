# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared test fixtures for frit tests.'''

from pathlib import Path
from typing import TYPE_CHECKING
lazy import errno
lazy import os

lazy from compression import zstd
lazy from shutil import copyfileobj
lazy from threading import Lock

import pytest
lazy import platformdirs

lazy import frit.core.filelock as filelock_module

lazy from .helpers import SYNTHETIC_ROMS

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

TESTDATA: Final = Path(__file__).parent / 'data'


@pytest.fixture(scope='session')
def get_test_data(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], Path]:
    '''Prepare the requested test data entry and return its path.'''
    unpacked: dict[str, Path] = dict()
    tmp_path = tmp_path_factory.mktemp('data')

    def f(name: str) -> Path:
        if (TESTDATA / name).exists():
            return TESTDATA / name

        if name in unpacked:
            return unpacked[name]

        if name in SYNTHETIC_ROMS:
            target = tmp_path / name
            target.write_bytes(SYNTHETIC_ROMS[name]())
            unpacked[name] = target

            return target

        if (TESTDATA / f'{name}.zst').exists():
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)

            with open(target, 'wb') as t:
                with zstd.open(TESTDATA / f'{name}.zst', 'rb') as z:
                    copyfileobj(z, t)

            unpacked[name] = target

            return target

        raise RuntimeError(f'Requested test data {name} does not exist')

    return f


@pytest.fixture(autouse=True)
def config_home(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> Path:
    '''Point the user configuration directory at an empty temporary directory.

    This keeps configuration files belonging to the user running the tests from affecting them.
    '''
    path = tmp_path_factory.mktemp('config-home')
    monkeypatch.setattr(platformdirs, 'user_config_path', lambda *args, **kwargs: path)
    return path


@pytest.fixture(autouse=True)
def cache_home(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> Path:
    '''Point the user cache directory at an empty temporary directory.

    This keeps tests from reading or writing the caches of the user running them.
    '''
    path = tmp_path_factory.mktemp('cache-home')
    monkeypatch.setattr(platformdirs, 'user_cache_path', lambda *args, **kwargs: path)
    return path


class FakeMsvcrt:
    '''Emulates the byte-range locks of msvcrt.locking() on other platforms.

       As on Windows, locks are taken on the bytes from the position of the
       file descriptor, exclude overlapping locks taken through any other
       descriptor of the same file, and fail at once with OSError when they
       cannot be taken.'''
    __slots__ = ('__lock', 'ranges')

    LK_UNLCK: Final = 0
    LK_NBLCK: Final = 2

    def __init__(self: Self) -> None:
        self.__lock = Lock()
        self.ranges: dict[tuple[int, int], list[tuple[int, int, int]]] = {}

    def locking(self: Self, fd: int, mode: int, nbytes: int, /) -> None:
        stat = os.fstat(fd)
        start = os.lseek(fd, 0, os.SEEK_CUR)
        held = (start, start + nbytes, fd)

        with self.__lock:
            ranges = self.ranges.setdefault((stat.st_dev, stat.st_ino), [])

            if mode == self.LK_UNLCK:
                ranges.remove(held)
            elif any(other_start < held[1] and start < other_end for other_start, other_end, _ in ranges):
                raise OSError(errno.EACCES, 'Locked by another handle')
            else:
                ranges.append(held)


@pytest.fixture
def fake_windows(monkeypatch: pytest.MonkeyPatch) -> FakeMsvcrt:
    '''Make frit.core.filelock take locks as on Windows, with FakeMsvcrt in place of msvcrt.'''
    fake = FakeMsvcrt()
    monkeypatch.setattr(filelock_module, '_windows', lambda: True)
    monkeypatch.setattr(filelock_module, '_msvcrt', lambda: fake)
    return fake
