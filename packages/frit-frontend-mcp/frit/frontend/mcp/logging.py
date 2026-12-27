# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Logging configuration and live log file reopening for the frit MCP server.'''

import logging

from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy import os
lazy import sys

lazy from pathlib import Path
lazy from threading import Lock

lazy from frit.frontend._common.logging import FILE_LOG_DATEFMT, FILE_LOG_FORMAT, NONE_LOG_LEVEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Final, Self, TextIO

    from frit.config import Config

#: The level used if neither the command line nor the configuration specifies one.
_DEFAULT_LEVEL: Final = 'INFO'


class _ManagedFileHandler(logging.FileHandler):
    '''FileHandler that refuses to reopen its stream after being permanently closed.

       The flag is separate from `logging.Handler._closed`, which close() also sets when LogManager.reopen()
       closes the stream only to open it again.'''
    __slots__ = ('__retired',)

    def __init__(self: Self, filename: str) -> None:
        self.__retired = False
        super().__init__(filename)

    def emit(self: Self, record: logging.LogRecord) -> None:
        # handle() holds the handler lock while calling this, so the flag cannot change during the call.
        if self.__retired:
            return
        super().emit(record)

    def close_permanently(self: Self) -> None:
        '''Flush and close the stream, and drop any records emitted afterward instead of reopening the file.'''
        self.acquire()
        try:
            self.__retired = True
            self.flush()
            self.close()
        finally:
            self.release()


class LogManager:
    '''Manage root logger handlers for the MCP server, supporting live reconfiguration and reopening.'''

    __slots__ = ('__cli_file', '__cli_level', '__console_handler', '__file_handler', '__formatter', '__lock', '__null_handler')

    def __init__(self: Self, cli_level: str | None = None, cli_file: Path | None = None) -> None:
        self.__cli_level = cli_level.upper() if cli_level is not None else None
        self.__cli_file = cli_file
        self.__console_handler: logging.StreamHandler[TextIO] | None = None
        self.__file_handler: _ManagedFileHandler | None = None
        self.__formatter: logging.Formatter | None = None
        self.__lock = Lock()
        self.__null_handler: logging.NullHandler | None = None

    def _get_formatter(self: Self) -> logging.Formatter:
        if self.__formatter is None:
            self.__formatter = logging.Formatter(FILE_LOG_FORMAT, datefmt=FILE_LOG_DATEFMT)
        return self.__formatter

    def _close_file_handler(self: Self, root: logging.Logger) -> None:
        if self.__file_handler is None:
            return
        handler = self.__file_handler
        self.__file_handler = None
        root.removeHandler(handler)
        handler.close_permanently()

    def _close_console_handler(self: Self, root: logging.Logger) -> None:
        if self.__console_handler is None:
            return
        handler = self.__console_handler
        self.__console_handler = None
        root.removeHandler(handler)
        handler.acquire()
        try:
            handler.flush()
            handler.close()
        finally:
            handler.release()

    def _remove_null_handler(self: Self, root: logging.Logger) -> None:
        if self.__null_handler is not None:
            root.removeHandler(self.__null_handler)
            self.__null_handler = None

    def configure(self: Self, config: Config) -> None:
        '''Apply logging settings from `config`, honoring CLI overrides and keeping unchanged log files open.'''
        with self.prepare(config) as apply:
            apply()

    @contextmanager
    def prepare(self: Self, config: Config) -> Iterator[Callable[[], None]]:
        '''Open a replacement file before changing the active settings.

           Call the returned function once to apply the settings. An unused
           replacement handler is closed when this context exits.'''
        level = self.__cli_level or config.logging.level or _DEFAULT_LEVEL
        log_file = self.__cli_file if self.__cli_file is not None else config.logging.file
        normalized_level = level.upper()
        root = logging.getLogger()

        target = os.path.abspath(log_file) if log_file is not None and normalized_level != 'NONE' else None

        with self.__lock:
            replacement = None
            if target is not None and (self.__file_handler is None or self.__file_handler.baseFilename != target):
                Path(target).parent.mkdir(parents=True, exist_ok=True)
                replacement = _ManagedFileHandler(target)

            def apply() -> None:
                nonlocal replacement
                if normalized_level == 'NONE':
                    # Without any handler, logging would print warnings and errors to stderr.
                    if self.__null_handler is None:
                        self.__null_handler = logging.NullHandler()
                        root.addHandler(self.__null_handler)

                    self._close_file_handler(root)
                    self._close_console_handler(root)
                    root.setLevel(NONE_LOG_LEVEL)
                    return

                # Handlers have a level as well, as records from worker processes started with an earlier level bypass that of the logger.
                # It is set before a new handler is added, as other threads may be logging.
                # New handlers are added before the old ones are removed, so that no messages are lost.
                if target is None:
                    if self.__console_handler is None:
                        console = logging.StreamHandler(sys.stderr)
                        console.setFormatter(self._get_formatter())
                        console.setLevel(normalized_level)
                        root.addHandler(console)
                        self.__console_handler = console
                    else:
                        self.__console_handler.setLevel(normalized_level)

                    self._close_file_handler(root)
                else:
                    if replacement is not None:
                        replacement.setFormatter(self._get_formatter())
                        replacement.setLevel(normalized_level)
                        root.addHandler(replacement)
                        self._close_file_handler(root)
                        self.__file_handler = replacement
                        replacement = None
                    elif self.__file_handler is not None:
                        self.__file_handler.setLevel(normalized_level)

                    self._close_console_handler(root)

                self._remove_null_handler(root)
                root.setLevel(normalized_level)

            try:
                yield apply
            finally:
                if replacement is not None:
                    replacement.close()

    def reopen(self: Self) -> None:
        '''Flush, close, and reopen the active log file handler, if one is open.'''
        with self.__lock:
            if self.__file_handler is None:
                return
            handler = self.__file_handler
            handler.acquire()
            try:
                handler.flush()
                handler.close()
                handler.stream = handler._open()
            finally:
                handler.release()

    def close(self: Self) -> None:
        '''Close and remove all handlers managed by this instance.'''
        root = logging.getLogger()
        with self.__lock:
            self._close_file_handler(root)
            self._close_console_handler(root)
            self._remove_null_handler(root)
