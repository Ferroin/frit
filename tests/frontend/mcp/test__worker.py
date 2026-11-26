# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the preparation of worker processes of the MCP server, and for its ROM cache, in frit.frontend.mcp._worker.'''

import logging

from typing import TYPE_CHECKING, cast
lazy import multiprocessing

lazy from logging.handlers import QueueHandler

import pytest

lazy import frit.frontend.mcp._worker as worker_module

lazy from frit.config import Config
lazy from frit.core.file import open_file
lazy from frit.core.types.exceptions import InvalidPath

if TYPE_CHECKING:
    from collections.abc import Iterator
    from multiprocessing.queues import Queue
    from pathlib import Path

    from frit.core.rom.base import ROM


@pytest.fixture
def root_logger() -> Iterator[logging.Logger]:
    '''Restore the handlers and level of the root logger after a test.'''
    root = logging.getLogger()
    handlers = tuple(root.handlers)
    level = root.level

    try:
        yield root
    finally:
        for handler in tuple(root.handlers):
            root.removeHandler(handler)

        for handler in handlers:
            root.addHandler(handler)

        root.setLevel(level)


@pytest.mark.parametrize('forward', (True, False))
def test_initialize(monkeypatch: pytest.MonkeyPatch, root_logger: logging.Logger, forward: bool) -> None:
    '''initialize() MUST forward log records, load plugins, apply `concurrency.readers` and `cache.file-check-interval`, and set up the ROM cache.'''
    config = Config.model_validate({'version': 0, 'concurrency': {'readers': 3}, 'cache': {'file-check-interval': 25}})
    loaded: list[Config] = []
    threads: list[int | None] = []
    intervals: list[float] = []
    monkeypatch.setattr(worker_module, 'load_plugin_modules', loaded.append)
    monkeypatch.setattr(worker_module, 'set_max_threads', threads.append)
    monkeypatch.setattr(worker_module, 'set_change_check_interval', intervals.append)
    monkeypatch.setattr(worker_module, '_ROMS', None)
    queue: Queue[logging.LogRecord] = multiprocessing.get_context().Queue()
    root_logger.addHandler(logging.NullHandler())

    worker_module.initialize(config, queue if forward else None, logging.WARNING, 3)

    assert loaded == [config]
    assert threads == [3]
    assert intervals == [0.025]
    assert root_logger.level == logging.WARNING
    assert [type(x) for x in root_logger.handlers] == ([QueueHandler] if forward else [])
    assert worker_module.call(lambda roms, value: (roms, value), 'x') == (worker_module._ROMS, 'x')
    assert isinstance(worker_module._ROMS, worker_module.ROMCache)

    if forward:
        logging.getLogger('frit.test').warning('forwarded')
        logging.getLogger('frit.test').info('dropped')
        assert queue.get(timeout=5).getMessage() == 'forwarded'
        logging.getLogger('frit.test').warning('last')
        assert queue.get(timeout=5).getMessage() == 'last'

    queue.close()
    queue.join_thread()


def test_call_uninitialized(monkeypatch: pytest.MonkeyPatch) -> None:
    '''call() MUST refuse to run task functions in a process that was not initialized.'''
    monkeypatch.setattr(worker_module, '_ROMS', None)

    with pytest.raises(RuntimeError, match='not initialized'):
        worker_module.call(lambda _roms: None)


class _FakeROM:
    '''Stands in for a ROM, reading a sibling file when loaded or on demand, as multi-file ROMs do.'''
    __slots__ = ('path',)

    def __init__(self: _FakeROM, path: Path, *, sibling: str | None = None) -> None:
        self.path = path

        if sibling is not None:
            self.read(sibling)

    def read(self: _FakeROM, name: str) -> bytes:
        try:
            with open_file(self.path.with_name(name)) as opened:
                return opened.file.read()
        except InvalidPath:
            return b''


def _use(roms: worker_module.ROMCache, path: Path, loads: list[_FakeROM], sibling: str | None = None) -> _FakeROM:
    def load() -> ROM:
        rom = _FakeROM(path, sibling=sibling)
        loads.append(rom)
        return cast('ROM', rom)

    with roms.use(path, (None, (), ()), load) as rom:
        return cast('_FakeROM', rom)


def test_rom_cache_file_changes(tmp_path: Path) -> None:
    '''ROMs MUST be reused while their file is unchanged, and loaded again once it was stored again.'''
    roms = worker_module.ROMCache(4)
    path = tmp_path / 'game.bin'
    path.write_bytes(b'a')
    loads: list[_FakeROM] = []

    first = _use(roms, path, loads)
    assert _use(roms, path, loads) is first
    assert len(loads) == 1

    path.unlink()
    path.write_bytes(b'ab')
    assert _use(roms, path, loads) is not first
    assert len(loads) == 2


def test_rom_cache_other_file_changes(tmp_path: Path) -> None:
    '''ROMs MUST be loaded again once another file read while loading them is created or changed.'''
    roms = worker_module.ROMCache(4)
    path = tmp_path / 'game.cue'
    path.write_bytes(b'a')
    sibling = tmp_path / 'game.bin'
    loads: list[_FakeROM] = []

    _use(roms, path, loads, 'game.bin')
    _use(roms, path, loads, 'game.bin')
    assert len(loads) == 1

    sibling.write_bytes(b'b')
    _use(roms, path, loads, 'game.bin')
    assert len(loads) == 2

    sibling.write_bytes(b'bc')
    _use(roms, path, loads, 'game.bin')
    _use(roms, path, loads, 'game.bin')
    assert len(loads) == 3


def test_rom_cache_files_read_on_demand(tmp_path: Path) -> None:
    '''ROMs MUST be loaded again once a file they read while they were used changes.'''
    roms = worker_module.ROMCache(4)
    path = tmp_path / 'game.cue'
    path.write_bytes(b'a')
    sibling = tmp_path / 'game.bin'
    sibling.write_bytes(b'b')
    loads: list[_FakeROM] = []

    def load() -> ROM:
        loads.append(_FakeROM(path))
        return cast('ROM', loads[-1])

    with roms.use(path, (None, (), ()), load) as rom:
        assert cast('_FakeROM', rom).read('game.bin') == b'b'

    assert _use(roms, path, loads) is loads[0]
    sibling.write_bytes(b'bc')
    assert _use(roms, path, loads) is not loads[0]
    assert len(loads) == 2


def test_rom_cache_options(tmp_path: Path) -> None:
    '''ROMs loaded with different options MUST be kept separately.'''
    roms = worker_module.ROMCache(4)
    path = tmp_path / 'game.bin'
    path.write_bytes(b'a')

    with roms.use(path, (None, (), ()), lambda: cast('ROM', _FakeROM(path))) as first:
        pass

    with roms.use(path, ('atari-lynx-lnx', (), ()), lambda: cast('ROM', _FakeROM(path))) as second:
        assert second is not first


def test_rom_cache_concurrent_use(tmp_path: Path) -> None:
    '''Concurrent uses of one ROM MUST load it once and be serialized, while recording what each use reads.'''
    from threading import Barrier, Thread

    roms = worker_module.ROMCache(4)
    path = tmp_path / 'game.cue'
    path.write_bytes(b'a')
    (tmp_path / 'game.bin').write_bytes(b'b')
    loads: list[_FakeROM] = []
    active: list[int] = []
    overlaps: list[int] = []
    barrier = Barrier(8)

    def load() -> ROM:
        loads.append(_FakeROM(path))
        return cast('ROM', loads[-1])

    def worker() -> None:
        barrier.wait()
        for _ in range(20):
            with roms.use(path, (None, (), ()), load) as rom:
                active.append(1)
                if len(active) > 1:
                    overlaps.append(1)
                assert cast('_FakeROM', rom).read('game.bin') == b'b'
                active.pop()

    threads = [Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(loads) == 1
    assert overlaps == []
