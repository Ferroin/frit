# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Connection settings and maintenance for FRIT's SQLite databases.'''

import logging
import os
import sqlite3

from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING, Literal, get_args
lazy from contextlib import suppress
lazy from urllib.parse import quote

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

type ClockTable = Literal['record', 'metadata', 'entry']

# The statements of clock_scan() for each table: read the next rows, clear their marks, and find the end of the next round.
_CLOCK_STATEMENTS: Final[frozendict[ClockTable, tuple[str, str, str]]] = frozendict({
    'record': (
        'SELECT id, mark FROM record WHERE id > ? AND id <= ? ORDER BY id LIMIT ?',
        'UPDATE record SET mark = 1 WHERE id > ? AND id <= ? AND mark = 2',
        'SELECT max(id) FROM record',
    ),
    'metadata': (
        'SELECT id, mark FROM metadata WHERE id > ? AND id <= ? ORDER BY id LIMIT ?',
        'UPDATE metadata SET mark = 1 WHERE id > ? AND id <= ? AND mark = 2',
        'SELECT max(id) FROM metadata',
    ),
    'entry': (
        'SELECT id, mark FROM entry WHERE id > ? AND id <= ? ORDER BY id LIMIT ?',
        'UPDATE entry SET mark = 1 WHERE id > ? AND id <= ? AND mark = 2',
        'SELECT max(id) FROM entry',
    ),
})


@dataclass(frozen=True, kw_only=True, slots=True)
class ClockScan:
    '''The result of one step of clock_scan().'''
    remove: tuple[int, ...]
    '''The ids of the rows that the caller should delete.'''
    position: int
    '''The `position` of the next step.'''
    end: int
    '''The `end` of the next step.'''
    looked_at: int
    '''How many rows were looked at, or 0 if this step only started a new round.'''


def set_sqlite_settings(journal_mode: JournalMode | None, journal_size_limit: int) -> None:
    '''Set the process-wide SQLite options for subsequent connections.

       A `journal_mode` of `None` means that the user has not chosen a
       mode, so that each database uses its own default.'''
    if journal_mode is not None and journal_mode not in get_args(JournalMode.__value__):
        raise ValueError(f'Unsupported SQLite journal mode {journal_mode!r}')
    global _settings
    with _SETTINGS_LOCK:
        _settings = journal_mode, journal_size_limit


def get_journal_mode(default: JournalMode = DEFAULT_JOURNAL_MODE) -> JournalMode:
    '''Return the journal mode that connect() asks for with `default` as its `default_journal_mode`.'''
    with _SETTINGS_LOCK:
        return _settings[0] or default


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


def clock_scan(db: sqlite3.Connection, table: ClockTable, /, *, position: int, end: int, limit: int, max_remove: int | None = None) -> ClockScan:
    '''Go through the next rows of a table with the CLOCK rule, which decides what to remove from a cache.

       The table MUST have an integer primary key `id`, and a column `mark`
       that is 0 for new rows, 1 for used ones, and 2 for used ones that
       were used again since the rule last came to them. This looks at no
       more than `limit` rows with an `id` above `position` and up to
       `end`. It changes a mark of 2 to 1, and returns the ids of the rows
       that already had 1. New rows are skipped, but count toward the
       limit. Nothing is deleted, as what belongs to a row depends on the
       table.

       If `max_remove` is given, the scan stops at the row that makes the
       number of rows returned reach it, so that a caller that only needs
       to remove a few rows can still look at many at once. It MUST be
       positive.

       A round covers the rows that existed when it began, so that rows
       added since do not keep it from returning to old ones. If no rows
       are left in it, the result is the start of the next round, with
       `looked_at` set to 0. The first round starts with a `position` and
       `end` of 0.

       The caller MUST have a write transaction open, and MUST store
       `position` and `end` in the same transaction.'''
    select, unmark, last = _CLOCK_STATEMENTS[table]
    rows = db.execute(select, (position, end, limit)).fetchall()
    if not rows:
        return ClockScan(remove=(), position=0, end=db.execute(last).fetchone()[0] or 0, looked_at=0)

    remove: list[int] = []
    looked_at = 0

    for row, mark in rows:
        looked_at += 1

        if mark == 1:
            remove.append(row)

            if len(remove) == max_remove:
                break

    reached = rows[looked_at - 1][0]
    db.execute(unmark, (position, reached)).close()
    return ClockScan(remove=tuple(remove), position=reached, end=end, looked_at=looked_at)


def connect(
    database: str | Path, /, *, read_only: bool = False, uri: bool = False, timeout: float = 5,
    isolation_level: Literal['DEFERRED', 'IMMEDIATE', 'EXCLUSIVE'] | None = 'DEFERRED', check_same_thread: bool = True,
    default_journal_mode: JournalMode = DEFAULT_JOURNAL_MODE, optimize: bool = True, create: bool = True,
) -> sqlite3.Connection:
    '''Open a managed connection. Callers using read-only URIs must set `read_only`.

       `default_journal_mode` is used unless the user has chosen a mode. If
       `WAL` is selected but not available, `DEFAULT_JOURNAL_MODE` is used
       instead. If the mode cannot be changed because the database is busy,
       the database keeps the mode it has. Read-only connections never
       change the mode.

       If `optimize` is false, closing the connection does not run SQLite's
       opportunistic maintenance.

       If `create` is false, `database` MUST be a path, and a database that
       does not exist is an error with the code `SQLITE_CANTOPEN` instead of
       being created. Unlike with `mode=ro`, SQLite can still roll back a
       transaction that a stopped process left unfinished.'''
    with _SETTINGS_LOCK:
        journal_mode, journal_size_limit = _settings

    target = database

    if not create:
        # All special characters are quoted, including separators, so that SQLite does not take the server of a UNC path for
        # the authority of the URI.
        target = f'file:{quote(os.fsencode(database), safe="")}?mode=rw'
        uri = True

    db = sqlite3.connect(
        target, timeout=timeout, isolation_level=isolation_level, check_same_thread=check_same_thread,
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
