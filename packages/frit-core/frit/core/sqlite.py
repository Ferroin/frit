# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Connection settings and maintenance for FRIT's SQLite databases.'''

import os
import sqlite3

from threading import Lock
from typing import TYPE_CHECKING, Literal, get_args
lazy from contextlib import suppress

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

type JournalMode = Literal['DELETE', 'TRUNCATE', 'PERSIST', 'MEMORY', 'WAL']

DEFAULT_JOURNAL_MODE: Final[JournalMode] = 'TRUNCATE' if os.name == 'nt' else 'DELETE'
DEFAULT_JOURNAL_SIZE_LIMIT: Final = 0
_SETTINGS_LOCK: Final = Lock()
_settings = (DEFAULT_JOURNAL_MODE, DEFAULT_JOURNAL_SIZE_LIMIT)


def set_sqlite_settings(journal_mode: JournalMode, journal_size_limit: int) -> None:
    '''Set the process-wide SQLite options for subsequent connections.'''
    if journal_mode not in get_args(JournalMode.__value__):
        raise ValueError(f'Unsupported SQLite journal mode {journal_mode!r}')
    global _settings
    with _SETTINGS_LOCK:
        _settings = journal_mode, journal_size_limit


class _Connection(sqlite3.Connection):
    __slots__ = ('read_only',)

    read_only: bool

    def close(self: Self) -> None:
        '''Attempt opportunistic maintenance before releasing the database.'''
        try:
            if not self.read_only:
                # Already closed or failed connections may reject maintenance.
                with suppress(sqlite3.Error):
                    self.execute('PRAGMA optimize;').close()
        finally:
            super().close()


def connect(
    database: str | Path, /, *, read_only: bool = False, uri: bool = False, timeout: float = 5,
    isolation_level: Literal['DEFERRED', 'IMMEDIATE', 'EXCLUSIVE'] | None = 'DEFERRED', check_same_thread: bool = True,
) -> sqlite3.Connection:
    '''Open a managed connection. Callers using read-only URIs must set `read_only`.'''
    with _SETTINGS_LOCK:
        journal_mode, journal_size_limit = _settings

    db = sqlite3.connect(
        database, timeout=timeout, isolation_level=isolation_level, check_same_thread=check_same_thread,
        factory=_Connection, uri=uri,
    )
    db.read_only = read_only
    try:
        if not read_only:
            db.execute(f'PRAGMA journal_mode = {journal_mode}').close()
        db.execute(f'PRAGMA journal_size_limit = {journal_size_limit:d}').close()
    except BaseException:
        db.close()
        raise
    return db
