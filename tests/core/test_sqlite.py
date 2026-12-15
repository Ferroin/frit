# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for FRIT's SQLite connection lifecycle.'''

from typing import TYPE_CHECKING
lazy import sqlite3

import pytest

lazy from frit.core import sqlite

if TYPE_CHECKING:
    from pathlib import Path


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

