# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for persistent ROM report storage.'''

import sqlite3

from contextlib import closing
from typing import TYPE_CHECKING

from frit.core.rom.infocache import ROMInfoCache, ROMInfoEntry
from frit.core.util import path_fingerprint

if TYPE_CHECKING:
    from pathlib import Path


def test_prune(tmp_path: Path) -> None:
    '''Prune missing and invalid reports before live LRU entries, then reclaim pages.'''
    database = tmp_path / 'info.sqlite3'
    cache = ROMInfoCache(database, max_entries=8)
    for key in ('old', 'recent', 'missing', 'invalid'):
        source = tmp_path / key
        source.touch()
        cache.put(key, source, ROMInfoEntry(
            revision='', version='test', format_id='test', plugins={'plugins.test:rom': '2'},
            dependencies=((source, path_fingerprint(source)),), required=(source,),
            report={1: 'number', '1': 'string', '~1': key * 50_000}, selected=(), hashes={},
        ))

    (tmp_path / 'missing').unlink()
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE report SET encoding = 'unknown' WHERE key = 'invalid'")
        db.execute("UPDATE report SET accessed = 0 WHERE key = 'old'")
        db.execute("UPDATE report SET accessed = 1 WHERE key = 'recent'")
    initial_size = database.stat().st_size

    assert ROMInfoCache(database, max_entries=2).prune().removed == 2
    assert cache.get('old') is not None
    entry = cache.get('recent')
    assert entry is not None
    assert entry.report == {1: 'number', '1': 'string', '~1': 'recent' * 50_000}
    assert cache.get('missing') is None
    assert cache.get('invalid') is None
    assert database.stat().st_size < initial_size

    assert ROMInfoCache(database, max_entries=1).prune().removed == 1
    assert cache.get('old') is None
    assert cache.get('recent') is not None
