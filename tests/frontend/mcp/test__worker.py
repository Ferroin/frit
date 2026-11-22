# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the preparation of worker processes of the MCP server in frit.frontend.mcp._worker.'''

import logging

from typing import TYPE_CHECKING
lazy import multiprocessing

lazy from logging.handlers import QueueHandler

import pytest

lazy import frit.frontend.mcp._worker as worker_module

lazy from frit.config import Config

if TYPE_CHECKING:
    from collections.abc import Iterator
    from multiprocessing.queues import Queue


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
    '''initialize() MUST forward log records, load the configured plugins, apply `concurrency.readers`, and set up the ROM cache.'''
    config = Config.model_validate({'version': 0, 'concurrency': {'readers': 3}})
    loaded: list[Config] = []
    threads: list[int | None] = []
    monkeypatch.setattr(worker_module, 'load_plugin_modules', loaded.append)
    monkeypatch.setattr(worker_module, 'set_max_threads', threads.append)
    monkeypatch.setattr(worker_module, '_ROMS', None)
    queue: Queue[logging.LogRecord] = multiprocessing.get_context().Queue()
    root_logger.addHandler(logging.NullHandler())

    worker_module.initialize(config, queue if forward else None, logging.WARNING, 3)

    assert loaded == [config]
    assert threads == [3]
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
