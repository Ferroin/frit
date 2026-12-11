# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Persistent cache for the RetroAchievements Web API.'''

import logging

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import json
lazy import sqlite3
lazy import time

lazy from contextlib import closing
lazy from hashlib import sha256

lazy from frit.core.filelock import FileLock
lazy from frit.core.sqlite import connect

lazy from .api import API_HOST, RetroAchievementsError, _game_hashes, decode_consoles, decode_games

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Final, Self

    from .api import Console, Game, GameHash, RetroAchievementsClient

_LOGGER: Final = logging.getLogger(__name__)
_WEEK: Final = 7 * 24 * 60 * 60
_DAY: Final = 24 * 60 * 60
_PAGE_SIZE: Final = 1000


@dataclass(kw_only=True, frozen=True, slots=True)
class _Response:
    payload: str
    checked: float
    lifetime: int
    age: int
    modified: str | None

    def fresh(self: Self, now: float, cap: int | None) -> bool:
        lifetime = self.lifetime if cap is None else min(self.lifetime, cap)
        return self.checked <= now < self.checked + lifetime - self.age


def _max_age(control: str | None, default: int) -> int:
    for directive in (control or '').split(','):
        key, _, value = directive.strip().partition('=')
        value = value.strip().strip('"')
        if key.strip().lower() == 'max-age':
            return _unsigned_header(value, default)
    return default


def _unsigned_header(value: str, default: int) -> int:
    if not value.isascii() or not value.isdecimal():
        return default
    digits = value.lstrip('0')
    # SQLite persists INTEGER values as signed 64-bit numbers.
    return 2**63 - 1 if len(digits) > 19 else min(int(digits or '0'), 2**63 - 1)


class RetroAchievementsCache:
    '''One SQLite database per console, with a separate catalog and console selection.'''

    __slots__ = ('root', '_client', '_cap', '_lock_path')

    def __init__(
        self: Self, root: Path, client: Callable[[], RetroAchievementsClient], *,
        base_url: str | None = None, max_cache_ttl_seconds: int | None = None,
    ) -> None:
        origin = (base_url or f'https://{API_HOST}').rstrip('/')
        self.root = root / sha256(origin.encode()).hexdigest()
        self._lock_path = root.with_suffix('.sqlite.lock')
        self._client = client
        self._cap = max_cache_ttl_seconds

    @contextmanager
    def access(self: Self, *, shared: bool = True) -> Iterator[None]:
        '''Keep cache files in place for an operation.'''
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(self._lock_path, shared=shared):
            try:
                yield
            except sqlite3.Error as exc:
                raise RetroAchievementsError(f'RetroAchievements SQLite cache failed: {exc}') from exc

    @contextmanager
    def _writer(self: Self, name: str) -> Iterator[sqlite3.Connection]:
        with self.access():
            self.root.mkdir(parents=True, exist_ok=True)
            with (
                FileLock(self.root / f'{name}.lock'),
                closing(connect(self.root / f'{name}.sqlite3', timeout=10)) as db,
            ):
                db.executescript('''
                    BEGIN;
                    CREATE TABLE IF NOT EXISTS responses (
                        kind TEXT, id INTEGER, payload TEXT NOT NULL, checked REAL NOT NULL, lifetime INTEGER NOT NULL,
                        age INTEGER NOT NULL, modified TEXT, PRIMARY KEY (kind, id)
                    ) WITHOUT ROWID;
                    CREATE TABLE IF NOT EXISTS games (id INTEGER PRIMARY KEY, position INTEGER NOT NULL, payload TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS hashes (
                        md5 TEXT, game INTEGER, PRIMARY KEY (md5, game)
                    ) WITHOUT ROWID;
                    CREATE TABLE IF NOT EXISTS selection (id INTEGER PRIMARY KEY);
                    CREATE TABLE IF NOT EXISTS published (id INTEGER PRIMARY KEY CHECK (id = 1));
                    COMMIT;
                ''')
                yield db

    @contextmanager
    def _reader(self: Self, name: str) -> Iterator[sqlite3.Connection | None]:
        with self.access():
            path = self.root / f'{name}.sqlite3'
            if not path.is_file():
                yield None
                return
            with (
                FileLock(self.root / f'{name}.lock', shared=True),
                closing(connect(f'{path.absolute().as_uri()}?mode=ro', uri=True, read_only=True, timeout=10)) as db,
            ):
                initialized = db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'responses'").fetchone()
                yield db if initialized else None

    @staticmethod
    def _responses(db: sqlite3.Connection | None, kind: str) -> dict[int, _Response]:
        if db is None:
            return {}
        return {
            identifier: _Response(payload=payload, checked=checked, lifetime=lifetime, age=age, modified=modified)
            for identifier, payload, checked, lifetime, age, modified in db.execute(
                'SELECT id, payload, checked, lifetime, age, modified FROM responses WHERE kind = ?', (kind,),
            )
        }

    @staticmethod
    def _save(db: sqlite3.Connection, kind: str, identifier: int, response: _Response) -> None:
        db.execute(
            'INSERT OR REPLACE INTO responses VALUES (?, ?, ?, ?, ?, ?, ?)',
            (kind, identifier, response.payload, response.checked, response.lifetime, response.age, response.modified),
        )

    @staticmethod
    def _request(
        client: RetroAchievementsClient, endpoint: str, previous: _Response | None, default: int, **params: int,
    ) -> _Response:
        modified = previous.modified if previous else None
        reply, value = client.request_cached(endpoint, last_modified=modified, **params)
        if reply.status == 304 and (previous is None or modified is None):
            raise RetroAchievementsError(f'Unexpected HTTP 304 from {endpoint}')
        age = reply.age or ''
        return _Response(
            payload=previous.payload if reply.status == 304 and previous else json.dumps(value),
            checked=time.time(),
            lifetime=_max_age(reply.cache_control, previous.lifetime if reply.status == 304 and previous else default),
            age=_unsigned_header(age, 0),
            modified=reply.last_modified or (modified if reply.status == 304 else None),
        )

    def _fresh(self: Self, responses: dict[int, _Response]) -> bool:
        now = time.time()
        return bool(responses) and all(response.fresh(now, self._cap) for response in responses.values())

    @staticmethod
    def _compact(db: sqlite3.Connection) -> None:
        try:
            (free,) = db.execute('PRAGMA freelist_count').fetchone()
            (total,) = db.execute('PRAGMA page_count').fetchone()
            if total > 0 and free * 10 >= total:
                db.execute('VACUUM')
        except sqlite3.Error as exc:
            _LOGGER.warning(f'Could not compact the RetroAchievements cache: {exc}')

    def consoles(self: Self, *, force: bool = False, compact: bool = False) -> tuple[Console, ...]:
        with self._reader('catalog') as db:
            responses = self._responses(db, 'consoles')
        if not force and not compact and self._fresh(responses):
            return decode_consoles(json.loads(responses[0].payload))
        with self._writer('catalog') as db:
            responses = self._responses(db, 'consoles')
            if force or not self._fresh(responses):
                response = self._request(self._client(), 'API_GetConsoleIDs.php', responses.get(0), _WEEK, a=0, g=1)
                consoles = decode_consoles(json.loads(response.payload))
                with db:
                    self._save(db, 'consoles', 0, response)
            else:
                consoles = decode_consoles(json.loads(responses[0].payload))
            if compact:
                self._compact(db)
            return consoles

    def catalog_names(self: Self) -> dict[int, str]:
        '''Read available console display names from the cache.'''
        with self._reader('catalog') as db:
            response = self._responses(db, 'consoles').get(0)
        return {} if response is None else {console.id: console.name for console in decode_consoles(json.loads(response.payload))}

    def selection(self: Self) -> tuple[int, ...] | None:
        '''Return the console selection published by the last regular update, if any.'''
        with self._reader('catalog') as db:
            if db is None:
                return None
            db.execute('BEGIN')
            if db.execute('SELECT 1 FROM published').fetchone() is None:
                return None
            return tuple(row[0] for row in db.execute('SELECT id FROM selection ORDER BY id'))

    def publish(self: Self, consoles: tuple[int, ...], *, only_if_missing: bool = False) -> None:
        with self._writer('catalog') as db, db:
            if only_if_missing and db.execute('SELECT 1 FROM published').fetchone() is not None:
                return
            db.execute('DELETE FROM selection')
            db.executemany('INSERT INTO selection VALUES (?)', ((console,) for console in consoles))
            db.execute('INSERT OR IGNORE INTO published VALUES (1)')

    def compact_catalog(self: Self) -> None:
        if (self.root / 'catalog.sqlite3').is_file():
            with self._writer('catalog') as db:
                self._compact(db)

    def compact_inventory(self: Self, console: int) -> None:
        with self._writer(str(console)) as db:
            self._compact(db)

    def inventory_exists(self: Self, console: int) -> bool:
        with self._reader(str(console)) as db:
            return db is not None and db.execute("SELECT 1 FROM responses WHERE kind = 'page' LIMIT 1").fetchone() is not None

    def _inventory_fresh(self: Self, db: sqlite3.Connection | None) -> bool:
        if db is None:
            return False
        now = time.time()
        cap = self._cap
        total, expired = db.execute('''
            SELECT count(*), count(*) FILTER (
                WHERE checked > ? OR checked + min(lifetime, coalesce(?, lifetime)) - age <= ?
            ) FROM responses WHERE kind = 'page'
        ''', (now, cap, now)).fetchone()
        return bool(total and not expired)

    def inventory_fresh(self: Self, console: int) -> bool:
        with self._reader(str(console)) as db:
            return self._inventory_fresh(db)

    def ensure_inventory(self: Self, console: int, *, force: bool = False, compact: bool = False) -> bool:
        '''Ensure all inventory pages are current and report whether they were revalidated.'''
        if not force and not compact and self.inventory_fresh(console):
            return False
        with self._writer(str(console)) as db:
            refresh = force or not self._inventory_fresh(db)
            if refresh:
                self._refresh(db, console, self._responses(db, 'page'))
            if compact:
                self._compact(db)
            return refresh

    def _refresh(self: Self, db: sqlite3.Connection, console: int, previous: dict[int, _Response]) -> None:
        client = self._client()
        offset = 0
        pages: dict[int, _Response] = {}
        games: dict[int, str] = {}
        hashes: set[tuple[str, int]] = set()
        changed = False
        while True:
            old = None if changed else previous.get(offset)
            page = self._request(client, 'API_GetGameList.php', old, _WEEK, i=console, h=1, f=0, o=offset, c=_PAGE_SIZE)
            payload = json.loads(page.payload)
            decoded = decode_games(payload, console)
            if len(decoded) > _PAGE_SIZE:
                raise RetroAchievementsError('RetroAchievements returned more games than requested')
            for game, raw in zip(decoded, payload, strict=True):
                if game.id in games or game.console_id != console or 'Hashes' not in raw:
                    raise RetroAchievementsError(f'Invalid inventory for RetroAchievements console {console}')
                games[game.id] = json.dumps(raw)
                hashes.update((item.md5, game.id) for item in game.hashes)
            changed |= old is None or old.payload != page.payload
            pages[offset] = page
            if len(decoded) < _PAGE_SIZE:
                break
            offset += len(decoded)

        with db:
            if changed:
                db.execute('DELETE FROM hashes')
                db.execute('DELETE FROM games')
                db.executemany('INSERT INTO games VALUES (?, ?, ?)', ((game, pos, body) for pos, (game, body) in enumerate(games.items())))
                db.executemany('INSERT INTO hashes VALUES (?, ?)', hashes)
                db.execute('''
                    DELETE FROM responses WHERE kind = 'details' AND NOT EXISTS (
                        SELECT 1 FROM games WHERE games.id = responses.id
                    )
                ''')
            db.execute("DELETE FROM responses WHERE kind = 'page'")
            for offset, page in pages.items():
                self._save(db, 'page', offset, page)

    def games(self: Self, console: int, md5: str | None = None) -> tuple[Game, ...]:
        '''Read either the whole inventory or only games owning a given hash.'''
        with self.access():
            self.ensure_inventory(console)
            with self._reader(str(console)) as db:
                assert db is not None
                if md5 is None:
                    rows = db.execute('SELECT payload FROM games ORDER BY position')
                else:
                    rows = db.execute(
                        'SELECT payload FROM hashes JOIN games ON games.id = hashes.game WHERE md5 = ? ORDER BY games.position',
                        (md5.lower(),),
                    )
                return decode_games([json.loads(row[0]) for row in rows], console)

    def details(self: Self, console: int, game: int) -> tuple[GameHash, ...]:
        name = str(console)
        with self._reader(name) as db:
            response = self._detail(db, game)
        if response is not None and response.fresh(time.time(), self._cap):
            return _game_hashes(json.loads(response.payload))
        with self._writer(name) as db:
            response = self._detail(db, game)
            if response is not None and response.fresh(time.time(), self._cap):
                return _game_hashes(json.loads(response.payload))
            response = self._request(self._client(), 'API_GetGameHashes.php', response, _DAY, i=game)
            details = _game_hashes(json.loads(response.payload))
            with db:
                self._save(db, 'details', game, response)
            return details

    @staticmethod
    def _detail(db: sqlite3.Connection | None, game: int) -> _Response | None:
        if db is None:
            return None
        row = db.execute(
            "SELECT payload, checked, lifetime, age, modified FROM responses WHERE kind = 'details' AND id = ?", (game,),
        ).fetchone()
        return None if row is None else _Response(payload=row[0], checked=row[1], lifetime=row[2], age=row[3], modified=row[4])
