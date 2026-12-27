# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Logging support shared by the frontends.

   This covers capturing Python warnings as log records, and buffering the
   records logged before the logging configuration is known. How log
   records are presented is up to each frontend.'''

import logging
import warnings

from contextlib import contextmanager
from threading import Lock, RLock, local
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final, Self, TextIO

__all__: Final = (
    'FILE_LOG_DATEFMT',
    'FILE_LOG_FORMAT',
    'NONE_LOG_LEVEL',
    'LogRecordBuffer',
    'buffer_log_records',
    'capture_warnings',
    'disable_warning_capture',
    'enable_warning_capture',
)

#: The level of the root logger that disables logging, which is higher than that of any log record.
NONE_LOG_LEVEL: Final = logging.CRITICAL + 10

#: The format of log messages in log files.
FILE_LOG_FORMAT: Final = '%(asctime)s %(levelname)-7s %(name)-20s %(message)s'

#: The format of times in log files.
FILE_LOG_DATEFMT: Final = '%Y-%m-%d %H:%M:%S'

_WARNINGS_LOGGER: Final = logging.getLogger('py.warnings')


class _ShowWarning(Protocol):
    '''The signature of `warnings.showwarning()`.'''

    def __call__(
        self: Self, message: Warning | str, category: type[Warning], filename: str, lineno: int,
        file: TextIO | None = None, line: str | None = None,
    ) -> None: ...


class LogRecordBuffer:
    '''Holds the log records collected by `buffer_log_records()` until they can be handled.'''
    __slots__ = ('__lock', '__records')

    def __init__(self: Self) -> None:
        self.__lock = Lock()
        self.__records: list[logging.LogRecord] = []

    def add(self: Self, record: logging.LogRecord, /) -> None:
        '''Add a record to the buffer.'''
        with self.__lock:
            self.__records.append(record)

    def flush(self: Self) -> None:
        '''Handle the collected records as if they were logged now, in their original order, and clear the buffer.

           Records with a level that is not enabled any more are discarded.'''
        with self.__lock:
            records = tuple(self.__records)
            self.__records.clear()

        # The lock is not held here, as handlers can take other locks.
        for record in records:
            target = logging.getLogger(record.name)

            if target.isEnabledFor(record.levelno):
                target.handle(record)


class _BufferHandler(logging.Handler):
    '''Adds log records to a LogRecordBuffer.

       Instances have a __dict__, as those of logging.Handler do.'''
    __slots__ = ('__buffer',)

    def __init__(self: Self, buffer: LogRecordBuffer) -> None:
        super().__init__()
        self.__buffer = buffer

    def emit(self: Self, record: logging.LogRecord) -> None:
        self.__buffer.add(record)


@contextmanager
def buffer_log_records() -> Iterator[LogRecordBuffer]:
    '''Collect all log records logged in a `with` block, instead of handling them.

       This is meant for the time before logging is configured. It MUST only
       be used while no other thread logs messages, and only around code
       that logs a limited number of them, as they are all kept in memory.

       The records are discarded unless `LogRecordBuffer.flush()` is called,
       which should be done after logging has been configured. The handlers
       and the level of the root logger are restored at the end of the
       block.'''
    root = logging.getLogger()
    level = root.level
    handlers = tuple(root.handlers)
    buffer = LogRecordBuffer()
    handler = _BufferHandler(buffer)

    # The existing handlers are detached, as they would otherwise handle the records again when they are flushed.
    root.addHandler(handler)
    for existing in handlers:
        root.removeHandler(existing)
    root.setLevel(logging.NOTSET)

    try:
        yield buffer
    finally:
        root.setLevel(level)
        for existing in handlers:
            root.addHandler(existing)
        root.removeHandler(handler)


class _WarningCapture:
    '''Replaces `warnings.showwarning()` with a function that logs warnings for as long as anything needs it.'''
    __slots__ = ('__count', '__lock', '__original', '__state')

    def __init__(self: Self) -> None:
        self.__count = 0
        # Reentrant, as the garbage collector can cause a warning at any point, including while this is held.
        self.__lock = RLock()
        self.__original: _ShowWarning = warnings.showwarning
        # Whether the current thread is logging a warning.
        self.__state = local()

    def enable(self: Self) -> None:
        with self.__lock:
            if self.__count == 0:
                # Other code that saved the function during an earlier capture may have restored it since then.
                if warnings.showwarning != self.show:
                    self.__original = warnings.showwarning
                    warnings.showwarning = self.show

            self.__count += 1

    def disable(self: Self) -> None:
        with self.__lock:
            if self.__count == 0:
                raise RuntimeError('Warnings are not being captured')

            self.__count -= 1

            # A function that other code installed in the meantime is left alone.
            if self.__count == 0 and warnings.showwarning == self.show:
                warnings.showwarning = self.__original

    def show(
        self: Self, message: Warning | str, category: type[Warning], filename: str, lineno: int,
        file: TextIO | None = None, line: str | None = None,
    ) -> None:
        '''Log a warning, with the signature of `warnings.showwarning()`.'''
        with self.__lock:
            original = self.__original
            capturing = self.__count > 0

        # Warnings caused by logging a warning are shown as usual, as logging them could recurse or deadlock.
        if not capturing or file is not None or getattr(self.__state, 'active', False):
            original(message, category, filename, lineno, file, line)
            return

        self.__state.active = True

        try:
            location = f'{filename}:{lineno}: ' if filename else ''
            cause = message.__cause__ if isinstance(message, Warning) else None
            _WARNINGS_LOGGER.warning('%s', f'{location}{category.__name__}: {message}', exc_info=cause)
        finally:
            self.__state.active = False


_CAPTURE: Final = _WarningCapture()


def enable_warning_capture() -> None:
    '''Log Python warnings with the `py.warnings` logger, instead of printing them to stderr.

       Each warning is logged as a single `WARNING` record, with the
       traceback of its `__cause__` if it has one. The filters of
       the `warnings` module still decide which warnings are shown, and how
       often. This applies to the whole process until
       `disable_warning_capture()` has been called as many times as this
       function.'''
    _CAPTURE.enable()


def disable_warning_capture() -> None:
    '''Undo one call of `enable_warning_capture()`, raising RuntimeError if there is none left to undo.'''
    _CAPTURE.disable()


@contextmanager
def capture_warnings() -> Iterator[None]:
    '''Log Python warnings in a `with` block, as described for `enable_warning_capture()`.'''
    enable_warning_capture()

    try:
        yield
    finally:
        disable_warning_capture()
