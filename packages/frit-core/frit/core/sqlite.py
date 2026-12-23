# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Connection settings and maintenance for FRIT's SQLite databases.'''

import logging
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
_LOGGER: Final = logging.getLogger(__name__)
_SETTINGS_LOCK: Final = Lock()
_settings: tuple[JournalMode | None, int] = (None, DEFAULT_JOURNAL_SIZE_LIMIT)
_WAL_WARNED_LOCK: Final = Lock()
_WAL_WARNED: Final[set[str]] = set()


def set_sqlite_settings(journal_mode: JournalMode | None, journal_size_limit: int) -> None:
    '''Set the process-wide SQLite options for subsequent connections.

       A `journal_mode` of `None` means that the user has not chosen a
       mode, so that each database uses its own default.'''
    if journal_mode is not None and journal_mode not in get_args(JournalMode.__value__):
        raise ValueError(f'Unsupported SQLite journal mode {journal_mode!r}')
    global _settings
    with _SETTINGS_LOCK:
        _settings = journal_mode, journal_size_limit


class _Connection(sqlite3.Connection):
    __slots__ = ('optimize', 'read_only')

    optimize: bool
    read_only: bool

    def close(self: Self) -> None:
        '''Attempt opportunistic maintenance before releasing the database.'''
        try:
            if self.optimize and not self.read_only:
                # Already closed or failed connections may reject maintenance.
                with suppress(sqlite3.Error):
                    self.execute('PRAGMA optimize;').close()
        finally:
            super().close()


def _set_journal_mode(db: sqlite3.Connection, database: str | Path, mode: JournalMode, /, *, requested: bool) -> None:
    '''Set the journal mode of `db`, falling back to `DEFAULT_JOURNAL_MODE` if `WAL` cannot be used.

       `requested` states whether the user chose `mode`, in which case the
       fallback is logged as a warning once for each database.'''
    try:
        # SQLite reports the mode in use instead of raising an error if the filesystem does not support WAL.
        used = db.execute(f'PRAGMA journal_mode = {mode}').fetchone()[0]
        if mode != 'WAL' or used == 'wal':
            return
        db.execute(f'PRAGMA journal_mode = {DEFAULT_JOURNAL_MODE}').close()
    except sqlite3.OperationalError as exc:
        # The low byte of an extended error code is the primary one.
        if exc.sqlite_errorcode & 0xFF != sqlite3.SQLITE_BUSY:
            raise
        # Another connection prevents the change, so the database keeps the mode it has.
        _LOGGER.debug(f'{database}: Could not change the journal mode to {mode} because the database is busy')
        return

    if requested:
        key = str(database)
        with _WAL_WARNED_LOCK:
            if key in _WAL_WARNED:
                return
            _WAL_WARNED.add(key)
        _LOGGER.warning(f'{database}: SQLite journal mode WAL is not available, using {DEFAULT_JOURNAL_MODE} instead')


def connect(
    database: str | Path, /, *, read_only: bool = False, uri: bool = False, timeout: float = 5,
    isolation_level: Literal['DEFERRED', 'IMMEDIATE', 'EXCLUSIVE'] | None = 'DEFERRED', check_same_thread: bool = True,
    default_journal_mode: JournalMode = DEFAULT_JOURNAL_MODE, optimize: bool = True,
) -> sqlite3.Connection:
    '''Open a managed connection. Callers using read-only URIs must set `read_only`.

       `default_journal_mode` is used unless the user has chosen a mode. If
       `WAL` is selected but not available, `DEFAULT_JOURNAL_MODE` is used
       instead. If the mode cannot be changed because the database is busy,
       the database keeps the mode it has. Read-only connections never
       change the mode.

       If `optimize` is false, closing the connection does not run SQLite's
       opportunistic maintenance.'''
    with _SETTINGS_LOCK:
        journal_mode, journal_size_limit = _settings

    db = sqlite3.connect(
        database, timeout=timeout, isolation_level=isolation_level, check_same_thread=check_same_thread,
        factory=_Connection, uri=uri,
    )
    db.optimize = optimize
    db.read_only = read_only
    try:
        if not read_only:
            _set_journal_mode(db, database, journal_mode or default_journal_mode, requested=journal_mode is not None)
        db.execute(f'PRAGMA journal_size_limit = {journal_size_limit:d}').close()
    except BaseException:
        db.close()
        raise
    return db
