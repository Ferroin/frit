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

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Final, Self, TextIO

    from frit.config import Config

_LOG_FORMAT: Final = '%(asctime)s %(levelname)-7s %(name)-20s %(message)s'
_LOG_DATEFMT: Final = '%Y-%m-%d %H:%M:%S'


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

    __slots__ = ('__cli_file', '__cli_level', '__console_handler', '__file_handler', '__formatter', '__lock')

    def __init__(self: Self, cli_level: str | None = None, cli_file: Path | None = None) -> None:
        self.__cli_level = cli_level.upper() if cli_level is not None else None
        self.__cli_file = cli_file
        self.__console_handler: logging.StreamHandler[TextIO] | None = None
        self.__file_handler: _ManagedFileHandler | None = None
        self.__formatter: logging.Formatter | None = None
        self.__lock = Lock()

    def _get_formatter(self: Self) -> logging.Formatter:
        if self.__formatter is None:
            self.__formatter = logging.Formatter(_LOG_FORMAT, datefmt=_LOG_DATEFMT)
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

    def configure(self: Self, config: Config) -> None:
        '''Apply logging settings from `config`, honoring CLI overrides and keeping unchanged log files open.'''
        with self.prepare(config) as apply:
            apply()

    @contextmanager
    def prepare(self: Self, config: Config) -> Iterator[Callable[[], None]]:
        '''Open a replacement file before changing the active settings.

           Call the returned function once to apply the settings. An unused
           replacement handler is closed when this context exits.'''
        level = self.__cli_level if self.__cli_level is not None else config.logging.level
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
                    self._close_file_handler(root)
                    self._close_console_handler(root)
                    return

                formatter = self._get_formatter()
                console_level = 'ERROR' if target is not None else normalized_level
                if self.__console_handler is None:
                    console = logging.StreamHandler(sys.stderr)
                    console.setFormatter(formatter)
                    console.setLevel(console_level)
                    root.addHandler(console)
                    self.__console_handler = console
                else:
                    self.__console_handler.setLevel(console_level)

                if target is None or replacement is not None:
                    self._close_file_handler(root)
                if replacement is not None:
                    replacement.setFormatter(formatter)
                    replacement.setLevel(normalized_level)
                    root.addHandler(replacement)
                    self.__file_handler = replacement
                    replacement = None
                elif self.__file_handler is not None:
                    self.__file_handler.setLevel(normalized_level)

                root_level = 'ERROR' if target is not None and normalized_level == 'CRITICAL' else normalized_level
                root.setLevel(root_level)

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
