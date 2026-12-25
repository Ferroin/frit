# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for FRIT's SQLite connection lifecycle.'''

import logging
import sqlite3

from typing import TYPE_CHECKING
lazy from contextlib import closing

import pytest

from frit.core import sqlite
lazy from tests.helpers import require_file_name

if TYPE_CHECKING:
    from pathlib import Path
    from sqlite3 import _Parameters
    from typing import Self


class _NoWALConnection(sqlite._Connection):
    '''A connection to a database on a filesystem that does not support WAL.'''
    __slots__ = ()

    def execute(self: Self, sql: str, parameters: _Parameters = (), /) -> sqlite3.Cursor:
        # SQLite ignores the request and reports the mode in use, as a query for the mode does.
        return super().execute('PRAGMA journal_mode' if sql == 'PRAGMA journal_mode = WAL' else sql, parameters)


def test_connect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A writer MUST apply both PRAGMAs, and a read-only connection MUST preserve the stored mode.'''
    monkeypatch.setattr(sqlite, '_settings', ('WAL', 4096))
    path = tmp_path / 'cache.sqlite'
    db = sqlite.connect(path)
    try:
        assert db.execute('PRAGMA journal_mode').fetchone() == ('wal',)
        assert db.execute('PRAGMA journal_size_limit').fetchone() == (4096,)
        db.execute('CREATE TABLE cache (value INTEGER)').close()
    finally:
        db.close()

    sqlite.set_sqlite_settings('TRUNCATE', 0)
    db = sqlite.connect(f'{path.as_uri()}?mode=ro', uri=True, read_only=True)
    try:
        assert db.execute('PRAGMA journal_mode').fetchone() == ('wal',)
        assert db.execute('PRAGMA journal_size_limit').fetchone() == (0,)
        trace: list[str] = []
        db.set_trace_callback(trace.append)
    finally:
        db.close()
    assert trace == []

    db = sqlite.connect(path)
    try:
        assert db.execute('PRAGMA journal_mode').fetchone() == ('truncate',)
        trace.clear()
        db.set_trace_callback(trace.append)
    finally:
        db.close()
        db.close()
    assert trace == ['PRAGMA optimize;']


@pytest.mark.parametrize(('configured', 'default', 'expected'), (
    (None, None, sqlite.DEFAULT_JOURNAL_MODE),
    (None, 'WAL', 'WAL'),
    ('PERSIST', None, 'PERSIST'),
    ('PERSIST', 'WAL', 'PERSIST'),
))
def test_connect_journal_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, configured: sqlite.JournalMode | None, default: sqlite.JournalMode | None,
    expected: str,
) -> None:
    '''A mode set by the user MUST take precedence over the default mode of the database.'''
    monkeypatch.setattr(sqlite, '_settings', sqlite._settings)
    sqlite.set_sqlite_settings(configured, 0)
    path = tmp_path / 'cache.sqlite'
    with closing(sqlite.connect(path) if default is None else sqlite.connect(path, default_journal_mode=default)) as db:
        assert db.execute('PRAGMA journal_mode').fetchone() == (expected.lower(),)


def test_get_journal_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The mode that the user chose MUST be returned, or else the given default.'''
    monkeypatch.setattr(sqlite, '_settings', (None, 0))
    assert (sqlite.get_journal_mode(), sqlite.get_journal_mode('WAL')) == (sqlite.DEFAULT_JOURNAL_MODE, 'WAL')
    monkeypatch.setattr(sqlite, '_settings', ('PERSIST', 0))
    assert sqlite.get_journal_mode('WAL') == 'PERSIST'


def test_connect_without_optimize(tmp_path: Path) -> None:
    '''Closing a connection opened with `optimize=False` MUST NOT run maintenance.'''
    trace: list[str] = []
    with closing(sqlite.connect(tmp_path / 'cache.sqlite', optimize=False)) as db:
        db.set_trace_callback(trace.append)
    assert trace == []


@pytest.mark.parametrize('configured', (None, 'WAL'))
def test_connect_wal_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, configured: sqlite.JournalMode | None,
) -> None:
    '''Without WAL support, the platform's mode MUST be used, with one warning per database if the user asked for WAL.'''
    monkeypatch.setattr(sqlite, '_settings', (configured, 0))
    monkeypatch.setattr(sqlite, '_WAL_WARNED', set())
    monkeypatch.setattr(sqlite, '_Connection', _NoWALConnection)
    paths = (tmp_path / 'first.sqlite', tmp_path / 'second.sqlite')
    with caplog.at_level(logging.WARNING, logger='frit.core.sqlite'):
        for path in paths * 2:
            with closing(sqlite.connect(path, default_journal_mode='WAL')) as db:
                assert db.execute('PRAGMA journal_mode').fetchone() == (sqlite.DEFAULT_JOURNAL_MODE.lower(),)
    assert [x.getMessage().partition(': SQLite journal mode WAL')[0] for x in caplog.records] == (
        [] if configured is None else [str(x) for x in paths]
    )


@pytest.mark.parametrize(('current', 'configured'), (('DELETE', 'WAL'), ('WAL', 'DELETE')))
def test_connect_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, current: str, configured: sqlite.JournalMode,
) -> None:
    '''A connection MUST keep the mode of the database if another connection prevents changing it.'''
    monkeypatch.setattr(sqlite, '_settings', (configured, 4096))
    path = tmp_path / 'cache.sqlite'
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute(f'PRAGMA journal_mode = {current}').close()
        other.execute('CREATE TABLE cache (value INTEGER)').close()
        other.execute('BEGIN IMMEDIATE').close()
        with caplog.at_level(logging.WARNING, logger='frit.core.sqlite'), closing(sqlite.connect(path, timeout=0)) as db:
            assert db.execute('PRAGMA journal_mode').fetchone() == (current.lower(),)
            assert db.execute('PRAGMA journal_size_limit').fetchone() == (4096,)
            assert db.execute('SELECT * FROM cache').fetchall() == []
        other.execute('ROLLBACK').close()
    assert caplog.records == []

    with closing(sqlite.connect(path)) as db:
        assert db.execute('PRAGMA journal_mode').fetchone() == (configured.lower(),)


def test_connect_operational_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors other than a busy database MUST NOT be hidden when setting the journal mode.'''
    monkeypatch.setattr(sqlite, '_settings', ('WAL', 0))
    path = tmp_path / 'cache.sqlite'
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE cache (value INTEGER)').close()
    with pytest.raises(sqlite3.OperationalError, match='readonly database'):
        sqlite.connect(f'{path.as_uri()}?mode=ro', uri=True)
    path.unlink()


def test_connect_invalid_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A setup failure MUST preserve the SQLite exception and release the database file.'''
    monkeypatch.setattr(sqlite, '_settings', ('WAL', 0))
    path = tmp_path / 'invalid.sqlite'
    path.write_bytes(b'Invalid SQLite database')
    with pytest.raises(sqlite3.DatabaseError, match='file is not a database'):
        sqlite.connect(path)
    path.unlink()


def test_unsupported_journal_mode_rejected() -> None:
    '''set_sqlite_settings() MUST reject unsupported journal modes.'''
    from typing import Any, cast

    from frit.core.sqlite import set_sqlite_settings

    with pytest.raises(ValueError, match='Unsupported SQLite journal mode'):
        set_sqlite_settings(cast(Any, 'INVALID'), 1024)


@pytest.mark.parametrize('table', ('record', 'metadata', 'entry'))
def test_clock_scan(table: sqlite.ClockTable) -> None:
    '''A scan MUST clear marks, return used rows without one, skip new rows, and look at no more rows than allowed.'''
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY, mark INTEGER NOT NULL)').close()

        def marks() -> list[int]:
            return [mark for mark, in db.execute(f'SELECT mark FROM {table} ORDER BY id')]

        def scan(position: int, end: int, limit: int = 3) -> tuple[tuple[int, ...], int, int, int]:
            result = sqlite.clock_scan(db, table, position=position, end=end, limit=limit)
            return result.remove, result.position, result.end, result.looked_at

        assert scan(0, 0) == ((), 0, 0, 0)
        db.executemany(f'INSERT INTO {table} VALUES (?, ?)', ((1, 2), (3, 1), (5, 0), (6, 1), (7, 2), (9, 1))).close()
        assert scan(0, 0) == ((), 0, 9, 0)
        assert scan(0, 9) == ((3,), 5, 9, 3)
        assert marks() == [1, 1, 0, 1, 2, 1]
        # A row that was added since the round began is left for the next round. Nothing is deleted.
        db.execute(f'INSERT INTO {table} VALUES (10, 2)').close()
        assert scan(5, 9, 10) == ((6, 9), 9, 9, 3)
        assert marks() == [1, 1, 0, 1, 1, 1, 2]
        assert scan(9, 9) == ((), 0, 10, 0)


def test_clock_scan_max_remove() -> None:
    '''A scan MUST stop at the last row that the caller wants to remove, and leave the marks after it.'''
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE entry (id INTEGER PRIMARY KEY, mark INTEGER NOT NULL)').close()
        db.executemany('INSERT INTO entry VALUES (?, ?)', enumerate((2, 1, 2, 1, 2, 1), 1)).close()
        result = sqlite.clock_scan(db, 'entry', position=0, end=6, limit=10, max_remove=2)
        assert result == sqlite.ClockScan(remove=(2, 4), position=4, end=6, looked_at=4)
        assert [mark for mark, in db.execute('SELECT mark FROM entry ORDER BY id')] == [1, 1, 1, 1, 2, 1]
        result = sqlite.clock_scan(db, 'entry', position=4, end=6, limit=10, max_remove=2)
        assert result == sqlite.ClockScan(remove=(6,), position=6, end=6, looked_at=2)


@pytest.mark.parametrize('name', ('cache.sqlite', 'a #%&=é.sqlite', 'a ?#%&=é.sqlite'))
def test_connect_without_creating(tmp_path: Path, name: str) -> None:
    '''Without `create`, a missing database MUST be an error and MUST NOT be created, and an existing one MUST be opened.'''
    require_file_name(tmp_path, name)
    path = tmp_path / name

    with pytest.raises(sqlite3.OperationalError) as error:
        sqlite.connect(path, create=False)

    assert error.value.sqlite_errorcode == sqlite3.SQLITE_CANTOPEN
    assert list(tmp_path.iterdir()) == []

    with closing(sqlite.connect(path)) as db, db:
        db.execute('CREATE TABLE cache (value INTEGER)').close()

    with closing(sqlite.connect(path, create=False)) as db:
        assert db.execute('SELECT count(*) FROM cache').fetchone() == (0,)

    # The default journal mode of Windows keeps the journal.
    assert {file.name for file in tmp_path.iterdir()} - {f'{name}-journal'} == {name}
