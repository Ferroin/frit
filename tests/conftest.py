# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared test fixtures for frit tests.'''

from pathlib import Path
from typing import TYPE_CHECKING
lazy import atexit
lazy import errno
lazy import gc
lazy import logging
lazy import os
lazy import sys

lazy from compression import zstd
lazy from shutil import copyfileobj
lazy from threading import Lock

import pytest
lazy import platformdirs

lazy import frit.config.plugins as config_plugins_module
lazy import frit.core.file as file_module
lazy import frit.core.file.tempfile as tempfile_module
lazy import frit.core.filelock as filelock_module
lazy import frit.core.plugin as plugin_module
lazy import frit.core.rom.hash as hash_module

lazy from .helpers import SYNTHETIC_ROMS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Final, Self

TESTDATA: Final = Path(__file__).parent / 'data'


@pytest.fixture
def stub_ra_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Allow clients whose requests are stubbed to initialize without the remote extra.'''
    from frit.core.dat.retroachievements import api

    def unexpected_request(path: str, headers: object) -> bytes:
        pytest.fail('The test must stub RetroAchievements requests')

    monkeypatch.setattr(api, 'REMOTE_AVAILABLE', True)
    monkeypatch.setattr(api, '_https_transport', lambda timeout: unexpected_request)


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
def restore_temp_file_defaults() -> Iterator[None]:
    '''Restore the temporary file defaults that frontends set from their configuration after each test.'''
    level = tempfile_module.get_compression_level()
    size = tempfile_module.get_max_memory_size()

    try:
        yield
    finally:
        # Assigned directly, as set_compression_level() needs zstd, which some tests make unavailable.
        tempfile_module._compression_level = level
        tempfile_module._max_memory_size = size


@pytest.fixture(autouse=True)
def open_file_check_every_access() -> Iterator[None]:
    '''Make open_file() check cached files for changes on every access, restoring the interval afterward.

    open_file() normally skips the check if it was done within the last few milliseconds, which would make tests that
    change a file and open it again depend on timing. Tests of that interval set it again themselves.
    '''
    saved = file_module.get_change_check_interval()
    file_module.set_change_check_interval(0)

    try:
        yield
    finally:
        file_module.set_change_check_interval(saved)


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


@pytest.fixture(autouse=True)
def state_home(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> Path:
    '''Point the user state directory at an empty temporary directory.

    This keeps tests from reading or writing the databases that FRIT manages for the user running them.
    '''
    path = tmp_path_factory.mktemp('state-home')
    monkeypatch.setattr(platformdirs, 'user_state_path', lambda *args, **kwargs: path)
    return path


@pytest.fixture(autouse=True)
def retroarch_home(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> Path:
    '''Point the directories searched for the libretro database kept by RetroArch at an empty temporary directory.

    This keeps the RetroArch installation of the user running the tests from being used as the libretro database.
    '''
    path = tmp_path_factory.mktemp('retroarch-home')
    monkeypatch.setenv('HOME', str(path))
    monkeypatch.setenv('USERPROFILE', str(path))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(path / '.config'))
    monkeypatch.setenv('APPDATA', str(path / 'AppData' / 'Roaming'))
    return path


@pytest.fixture
def database_manager(monkeypatch: pytest.MonkeyPatch) -> Iterator[plugin_module.PluginManager]:
    '''Replace the global plugin manager with a fresh one whose only default module provides the built-in databases.

    Database plugins configured by the frontends during a test then get the configuration of that test, rather than that
    of the first test that loaded them in the process.
    '''
    manager = plugin_module.PluginManager()
    manager.add_default_module('frit.core.dat.databases')
    monkeypatch.setattr(plugin_module, 'PLUGIN_MANAGER', manager)
    monkeypatch.setattr(config_plugins_module, 'PLUGIN_MANAGER', manager)

    try:
        yield manager
    finally:
        manager.shutdown()


def pytest_collection_finish(session: pytest.Session) -> None:
    '''Move the objects that exist once collection is done to the permanent generation of the garbage collector.

    The collected test items and the modules they come from live until the end of the session, so excluding them keeps
    every later full collection from traversing them again. Objects created by the tests are collected as usual.
    '''
    gc.collect()
    gc.freeze()


def pytest_unconfigure(config: pytest.Config) -> None:
    '''Freeze every remaining object at exit, so that the final garbage collection of the interpreter skips them.

    Only the memory of a process that is about to exit is left uncollected, and finalizers that frit relies on are run
    by the exit handlers and by reference counting rather than by that collection. This shortens interpreter shutdown,
    which the pytest-xdist controller waits for in each worker, by several seconds.
    '''
    atexit.register(gc.freeze)


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_protocol() -> Iterator[None]:
    '''Restore root logging after pytest finishes each test's capture phases.

    Frontend logging configuration can replace the root logger's handlers and level.
    Snapshot them outside setup, call, and teardown so pytest's phase-specific
    capture handlers are managed by pytest.
    '''
    root = logging.getLogger()
    handlers = root.handlers.copy()
    level = root.level
    try:
        yield
    finally:
        root.handlers = handlers
        root.setLevel(level)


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
def missing_optional_hashes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    '''Make the packages that provide the hashes in frit.core.rom.hash.OPTIONAL_HASHES impossible to import.'''
    for module in set(hash_module.OPTIONAL_HASHES.values()):
        monkeypatch.setitem(sys.modules, module, None)

    hash_module._module_available.cache_clear()
    yield
    hash_module._module_available.cache_clear()


@pytest.fixture
def fake_windows(monkeypatch: pytest.MonkeyPatch) -> FakeMsvcrt:
    '''Make frit.core.filelock take locks as on Windows, with FakeMsvcrt in place of msvcrt.'''
    fake = FakeMsvcrt()
    monkeypatch.setattr(filelock_module, '_windows', lambda: True)
    monkeypatch.setattr(filelock_module, '_msvcrt', lambda: fake)
    return fake
