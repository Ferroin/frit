# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the worker process support shared by the frontends.'''

import logging

from typing import TYPE_CHECKING, cast
lazy import warnings

lazy from queue import SimpleQueue

import pytest

from frit.frontend._common.logging import NONE_LOG_LEVEL, disable_warning_capture, enable_warning_capture
lazy from frit.config import Config
lazy from frit.frontend._common import workers
lazy from frit.frontend._common.workers import ForwardHandler, initialize_worker, send_logs_to_queue

if TYPE_CHECKING:
    from collections.abc import Iterator
    from multiprocessing.queues import Queue
    from typing import Self

_CONFIG: dict[str, object] = {
    'version': 1,
    'sqlite': {'journal_mode': 'PERSIST', 'journal_size_limit': 1024},
    'concurrency': {'readers': 3},
    'cache': {'file-check-interval': 25},
    'temp-files': {'compression-level': 5, 'max-memory-size': '1MiB'},
    'verify-container-hashes': False,
}


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[object]]:
    '''Record the values passed to the setters of the process-wide settings of `frit.core`.'''
    recorded: dict[str, list[object]] = {}
    for name in ('set_max_threads', 'set_change_check_interval', 'set_verify_recorded_hashes', 'set_compression_level',
                 'set_max_memory_size'):
        monkeypatch.setattr(workers, name, recorded.setdefault(name, []).append)
    monkeypatch.setattr(workers, 'set_sqlite_settings', lambda *args: recorded.setdefault('set_sqlite_settings', []).append(args))
    return recorded


@pytest.fixture
def root_logger(monkeypatch: pytest.MonkeyPatch) -> Iterator[logging.Logger]:
    '''Restore the handlers and level of the root logger, and stop capturing warnings, after the test.'''
    captures: list[None] = []

    def enable() -> None:
        enable_warning_capture()
        captures.append(None)

    monkeypatch.setattr(workers, 'enable_warning_capture', enable)
    root = logging.getLogger()
    handlers = tuple(root.handlers)
    level = root.level
    try:
        yield root
    finally:
        for _ in captures:
            disable_warning_capture()
        for handler in tuple(root.handlers):
            root.removeHandler(handler)
        for handler in handlers:
            root.addHandler(handler)
        root.setLevel(level)


def test_apply_core_settings(settings: dict[str, list[object]]) -> None:
    '''The options configuring `frit.core` MUST be applied to the whole process.'''
    workers.apply_core_settings(Config.model_validate(_CONFIG))
    assert settings == {
        'set_sqlite_settings': [('PERSIST', 1024)],
        'set_max_threads': [3],
        'set_change_check_interval': [0.025],
        'set_verify_recorded_hashes': [False],
        'set_compression_level': [5],
        'set_max_memory_size': [1 << 20],
    }


def test_apply_core_settings_default_journal_mode(settings: dict[str, list[object]]) -> None:
    '''An unset journal mode MUST be passed on as such, so that each database uses its own default.'''
    workers.apply_core_settings(Config(version=1))
    assert settings['set_sqlite_settings'] == [(None, 0)]


def test_initialize_worker(monkeypatch: pytest.MonkeyPatch, settings: dict[str, list[object]], root_logger: logging.Logger) -> None:
    '''Worker processes MUST forward log records, load the configured plugins, and apply the core settings.'''
    import multiprocessing

    from logging.handlers import QueueHandler

    config = Config.model_validate(_CONFIG)
    loaded: list[Config] = []
    monkeypatch.setattr(workers, 'load_plugin_modules', loaded.append)
    queue: Queue[logging.LogRecord] = multiprocessing.get_context().Queue()

    try:
        root_logger.addHandler(logging.NullHandler())
        initialize_worker(config, queue, logging.WARNING)
        assert [type(x) for x in root_logger.handlers] == [QueueHandler]
        assert root_logger.level == logging.WARNING
        logging.getLogger('frit.test').info('dropped')
        logging.getLogger('frit.test').warning('forwarded')
        assert queue.get(timeout=5).getMessage() == 'forwarded'
    finally:
        queue.close()
        queue.join_thread()

    assert loaded == [config]
    assert settings['set_max_threads'] == [3]


def test_forward_handler(caplog: pytest.LogCaptureFixture) -> None:
    '''Records received from worker processes MUST be handled by the logger of the same name.'''
    record = logging.LogRecord('frit.test.forward', logging.WARNING, __file__, 1, 'from a worker', None, None)
    with caplog.at_level(logging.WARNING, logger='frit.test.forward'):
        ForwardHandler().handle(record)
    assert [(x.name, x.getMessage()) for x in caplog.records] == [('frit.test.forward', 'from a worker')]


def test_forward_shared_warnings_once(root_logger: logging.Logger) -> None:
    '''A warning about the ROM cache that several workers log MUST be handled once, and all other records each time.'''
    records: list[tuple[str, str]] = []

    class Recorder(logging.Handler):
        __slots__ = ()

        def emit(self: Self, record: logging.LogRecord) -> None:
            records.append((record.name, record.getMessage()))

    root_logger.addHandler(Recorder())
    root_logger.setLevel(logging.INFO)
    handler = ForwardHandler()
    for _ in range(2):
        for name, level in (('frit.core.rom.cache', logging.WARNING), ('frit.core.rom.cache', logging.INFO), ('frit.other', logging.WARNING)):
            handler.handle(logging.LogRecord(name, level, __file__, 1, 'message %s', (level,), None))
    assert records == [
        ('frit.core.rom.cache', 'message 30'), ('frit.core.rom.cache', 'message 20'), ('frit.other', 'message 30'),
        ('frit.core.rom.cache', 'message 20'), ('frit.other', 'message 30'),
    ]


@pytest.mark.parametrize(('level', 'expected'), (
    (logging.WARNING, ['here.py:1: UserWarning: broken', 'logged']),
    (logging.ERROR, []),
    (NONE_LOG_LEVEL, []),
))
def test_send_warnings(level: int, expected: list[str], root_logger: logging.Logger, capfd: pytest.CaptureFixture[str]) -> None:
    '''Worker processes MUST send Python warnings like log records, and MUST NOT print them, even if logging is disabled.'''
    queue: SimpleQueue[logging.LogRecord] = SimpleQueue()
    send_logs_to_queue(cast('Queue[logging.LogRecord]', queue), level)
    warnings.warn_explicit('broken', UserWarning, 'here.py', 1)
    logging.getLogger('frit.test').warning('logged')

    assert [queue.get().getMessage() for _ in range(queue.qsize())] == expected
    assert capfd.readouterr() == ('', '')


def test_forward_python_warnings_once(caplog: pytest.LogCaptureFixture) -> None:
    '''A Python warning that several workers send MUST be handled once.'''
    handler = ForwardHandler()
    for _ in range(3):
        handler.handle(logging.LogRecord('py.warnings', logging.WARNING, __file__, 1, '%s', ('same',), None))
    assert caplog.messages == ['same']
