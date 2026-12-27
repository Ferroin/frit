# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Process-wide settings and worker process support shared by the frontends.'''

import logging

from typing import TYPE_CHECKING
lazy from logging.handlers import QueueHandler

lazy from frit.config import load_plugin_modules
lazy from frit.core.file import set_change_check_interval
lazy from frit.core.file.expansion import set_max_expanded_size
lazy from frit.core.file.tempfile import set_compression_level, set_max_memory_size
lazy from frit.core.rom.hash import set_verify_recorded_hashes
lazy from frit.core.sqlite import set_sqlite_settings
lazy from frit.core.threads import set_max_threads

lazy from .logging import NONE_LOG_LEVEL, enable_warning_capture

if TYPE_CHECKING:
    from multiprocessing.queues import Queue
    from typing import Final, Self

    from frit.config import Config

__all__: Final = (
    'ForwardHandler',
    'apply_core_settings',
    'initialize_worker',
    'send_logs_to_queue',
)


def apply_core_settings(config: Config) -> None:
    '''Apply the options of `config` that configure `frit.core` for the whole process.'''
    set_sqlite_settings(config.sqlite.journal_mode, config.sqlite.journal_size_limit)
    set_max_threads(config.concurrency.reader_threads)
    set_max_expanded_size(config.limits.max_expanded_size)
    set_change_check_interval(config.cache.file_check_seconds)
    set_verify_recorded_hashes(config.verify_container_hashes)
    set_compression_level(config.temp_files.compression_level)
    set_max_memory_size(config.temp_files.max_memory_size)


#: Loggers whose warnings are the same in all worker processes: those about a cache that they share, and Python warnings, such as
#: those for a broken plugin that each of them loads.
_SHARED_LOGGERS: Final = frozenset({'frit.core.rom.cache', 'frit.frontend._common.rom_cache', 'py.warnings'})


class ForwardHandler(logging.Handler):
    '''Handles log records received from worker processes with the logger of the same name in this process.

       If several worker processes log the same warning about the ROM cache,
       or the same Python warning, it is only handled once.

       Instances have a __dict__, as those of logging.Handler do.'''
    __slots__ = ('__seen',)

    def __init__(self: Self) -> None:
        super().__init__()
        self.__seen: set[str] = set()

    def emit(self: Self, record: logging.LogRecord) -> None:
        if record.name in _SHARED_LOGGERS and record.levelno >= logging.WARNING:
            message = record.getMessage()
            if message in self.__seen:
                return
            self.__seen.add(message)
        logging.getLogger(record.name).handle(record)


def send_logs_to_queue(log_queue: Queue[logging.LogRecord], log_level: int) -> None:
    '''Replace the handlers of the root logger of this process with one that sends records of at least `log_level` to
       `log_queue`, so that the parent process can handle them with a `ForwardHandler`.

       Python warnings are logged as well from then on, so that they are not
       printed to stderr by the process. If `log_level` is `NONE_LOG_LEVEL` or
       higher, nothing is sent.'''
    root = logging.getLogger()

    for handler in tuple(root.handlers):
        root.removeHandler(handler)

    if log_level >= NONE_LOG_LEVEL:
        # Without any handler, warnings and errors would be printed to stderr by the last resort handler of logging.
        root.addHandler(logging.NullHandler())
        root.setLevel(NONE_LOG_LEVEL)
    else:
        root.addHandler(QueueHandler(log_queue))
        root.setLevel(log_level)

    enable_warning_capture()


def initialize_worker(config: Config, log_queue: Queue[logging.LogRecord], log_level: int) -> None:
    '''Prepare a worker process of a frontend.

       Log records are sent to the parent process as by
       `send_logs_to_queue()`, the plugin modules selected by `config` are
       loaded, and the options of `config` that configure `frit.core` are
       applied.'''
    send_logs_to_queue(log_queue, log_level)
    load_plugin_modules(config)
    apply_core_settings(config)
