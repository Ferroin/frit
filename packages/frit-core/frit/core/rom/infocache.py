# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Persistent storage for ROM reports.'''

from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
lazy import json
lazy import stat

lazy from compression import zstd
lazy from sqlite3 import DatabaseError
lazy from time import time_ns
lazy from uuid import uuid4

lazy from frit.core.sqlite import connect

lazy from .hash import HASH_SELECTORS
lazy from ..filelock import FileLock
lazy from ..util import path_fingerprint

if TYPE_CHECKING:
    import sqlite3

    from collections.abc import Iterator
    from typing import Final, Literal, Self

    from ..types.info import SafeInfoProp
    from ..util import PathDependency, PathFingerprint

_JSON_ENCODING: Final = 'json'
_ZSTD_ENCODING: Final = 'json-zstd'
_COMPRESSION_LEVEL: Final = 1
_AUTO_MIN_BYTES: Final = 512
_SCHEMA: Final = 1

type HashLocation = tuple[str | int, ...]
type CachedHashes = dict[tuple[HashLocation, str], str]
type ROMInfoCompression = Literal['auto', 'always', 'never']
type _PathBinding = tuple[Path, Path]


@dataclass(frozen=True, kw_only=True, slots=True)
class ROMInfoEntry:
    '''The report, hashes, and provenance of a single cache entry.'''

    revision: str
    version: str
    format_id: str
    plugins: dict[str, str]
    dependencies: tuple[PathDependency, ...]
    required: tuple[Path, ...]
    report: SafeInfoProp
    selected: tuple[str, ...] | None
    hashes: CachedHashes
    bindings: tuple[_PathBinding, ...] = ()
    '''Original absolute spellings to recheck when their canonical targets differ.'''


@dataclass(frozen=True, kw_only=True, slots=True)
class ROMInfoPruneResult:
    '''The number of cache entries removed and bytes reclaimed.'''

    removed: int
    freed: int


def _dump(value: object) -> str:
    return json.dumps(value, separators=(',', ':'))


def _pack_report(value: SafeInfoProp) -> SafeInfoProp:
    '''Escape integer keys without conflating them with strings in JSON objects.'''
    match value:
        case dict():
            return {
                f'~{key}' if isinstance(key, int) or key.startswith('~') else key: _pack_report(item)
                for key, item in value.items()
            }
        case list():
            return [_pack_report(item) for item in value]
        case _:
            return value


def _unpack_report(value: SafeInfoProp) -> SafeInfoProp:
    match value:
        case dict():
            return {
                key[1:] if key.startswith('~~') else int(key[1:]) if key.startswith('~') else key: _unpack_report(item)
                for key, item in value.items() if isinstance(key, str)
            }
        case list():
            return [_unpack_report(item) for item in value]
        case _:
            return value


def _absolute_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or '\0' in value:
        raise ValueError('Invalid ROM cache path')
    return path


def _path(value: str) -> Path:
    path = _absolute_path(value)
    if '..' in path.parts:
        raise ValueError('Invalid ROM cache path')
    return path


def canonical_rom_info_path(path: Path) -> Path:
    '''Resolve an input path, allowing a missing file or virtual archive member.'''
    return _path(str(path.resolve(strict=False)))


def _encode_report(report: SafeInfoProp, compression: ROMInfoCompression) -> tuple[str, str | bytes]:
    text = _dump(_pack_report(report))
    if compression == 'never':
        return _JSON_ENCODING, text
    data = text.encode()
    if compression == 'auto' and len(data) <= _AUTO_MIN_BYTES:
        return _JSON_ENCODING, text
    compressed = zstd.compress(data, level=_COMPRESSION_LEVEL)
    # Compare exactly, so a saving of precisely one percent qualifies.
    if compression == 'always' or len(compressed) * 100 <= len(data) * 99:
        return _ZSTD_ENCODING, compressed
    return _JSON_ENCODING, text


def _decode_report(encoding: str, data: str | bytes) -> SafeInfoProp:
    if encoding == _JSON_ENCODING and isinstance(data, str):
        text = data
    elif encoding == _ZSTD_ENCODING and isinstance(data, bytes):
        try:
            text = zstd.decompress(data).decode()
        except zstd.ZstdError as error:
            raise ValueError('Invalid Zstd ROM report') from error
    else:
        raise ValueError('Unsupported ROM report encoding')
    report = _unpack_report(json.loads(text))
    if not isinstance(report, dict):
        raise ValueError('Invalid ROM report')
    return report


def _hash_target(report: SafeInfoProp, location: HashLocation) -> bool:
    '''Check that a hash location refers to a hash mapping in the report.'''
    if not location or (location[-1] != 'hashes' and location[-3:-1] != ('hashes', 'components')):
        return False
    target = report
    for part in location:
        if isinstance(target, dict):
            target = target.get(part)
        elif isinstance(target, list) and isinstance(part, int) and 0 <= part < len(target):
            target = target[part]
        else:
            return False
    return isinstance(target, dict)


def _decode_payload(
    db: sqlite3.Connection, key: str, encoding: str, metadata: str | bytes, selected: str | None, hash_count: int,
) -> tuple[SafeInfoProp, tuple[str, ...] | None, CachedHashes]:
    '''Validate the report and separately stored hash data for lookup and pruning.'''
    report = _decode_report(encoding, metadata)
    names = None if selected is None else json.loads(selected)
    if selected is not None and (
        not isinstance(names, list) or any(not isinstance(name, str) or name not in HASH_SELECTORS for name in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError('Invalid ROM report hash selection')

    algorithms = {HASH_SELECTORS[name] for name in names or ()}
    hashes: CachedHashes = {}
    for raw_location, algorithm, value in db.execute('SELECT location, algorithm, value FROM hash WHERE entry = ?', (key,)):
        parts = json.loads(raw_location)
        if not isinstance(parts, list) or any(type(part) not in (str, int) for part in parts):
            raise ValueError('Invalid ROM report hash location')
        location = tuple(parts)
        if not _hash_target(report, location) or algorithm not in algorithms or not isinstance(value, str):
            raise ValueError('Invalid ROM report hash')
        hashes[location, algorithm] = value

    # A selected algorithm can have no digest for a particular component.
    if len(hashes) != hash_count:
        raise ValueError('Incorrect ROM report hash count')
    return report, None if names is None else tuple(names), hashes


def _decode_manifest(
    raw: str,
) -> tuple[tuple[Path, ...], tuple[PathDependency, ...], dict[str, str], tuple[_PathBinding, ...]]:
    required, dependencies, plugins, *extra = json.loads(raw)
    if len(extra) > 1:
        raise ValueError('Invalid ROM cache manifest')
    bindings = tuple((_absolute_path(alias), _path(path)) for alias, path in extra[0]) if extra else ()
    result: list[PathDependency] = []
    for source, fingerprint in dependencies:
        if fingerprint is None:
            result.append((_path(source), None))
        else:
            backing, *fields = fingerprint
            if len(fields) != 5 or any(type(field) is not int for field in fields):
                raise ValueError('Invalid ROM cache fingerprint')
            path = _path(source)
            observed = _path(backing)
            if not path.is_relative_to(observed):
                raise ValueError('Invalid ROM cache backing path')
            dev, ino, mode, size, mtime = fields
            result.append((path, (observed, dev, ino, mode, size, mtime)))
    if not isinstance(plugins, dict) or any(not isinstance(v, str) for v in plugins.values()):
        raise ValueError('Invalid ROM cache plugin versions')
    return tuple(map(_path, required)), tuple(result), plugins, bindings


def _normalize_dependency(path: Path, fingerprint: PathFingerprint) -> PathDependency:
    '''Record a missing path independently of unrelated changes to its parent directory.'''
    absolute = canonical_rom_info_path(path)
    if fingerprint is None:
        return absolute, None
    backing = absolute if fingerprint[0] == path else canonical_rom_info_path(fingerprint[0])
    if backing != absolute and stat.S_ISDIR(fingerprint[3]):
        return absolute, None
    return absolute, (backing, *fingerprint[1:])


def _dependencies_unchanged(dependencies: tuple[PathDependency, ...], bindings: tuple[_PathBinding, ...]) -> bool:
    if not all(_normalize_dependency(path, path_fingerprint(path)) == (path, state) for path, state in dependencies):
        return False
    # A link can be retargeted, or an intermediate directory can disappear,
    # while the previously resolved file itself stays unchanged.
    states = dict(dependencies)
    return all(
        target in states and _normalize_dependency(alias, path_fingerprint(alias)) == (target, states[target])
        for alias, target in bindings
    )


def _source_exists(path: Path) -> bool:
    fingerprint = path_fingerprint(path)
    return fingerprint is not None and (
        fingerprint[0] == path or stat.S_ISREG(fingerprint[3])
    )


class ROMInfoCache:
    '''A bounded disk cache of serialized ROM reports, safe across processes.

       The compression policy applies when writing reports. Readers and
       pruning accept both plain JSON and Zstd-compressed JSON.
    '''

    __slots__ = ('__path', '__max_entries', '__compression')

    def __init__(self: Self, path: Path, *, max_entries: int, compression: ROMInfoCompression = 'auto') -> None:
        self.__path = path
        self.__max_entries = max_entries
        self.__compression = compression

    @contextmanager
    def __connect(self: Self) -> Iterator[sqlite3.Connection]:
        self.__path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(self.__path.with_suffix('.lock')), closing(connect(self.__path)) as db:
            db.execute('PRAGMA foreign_keys = ON')
            schema = db.execute('PRAGMA user_version').fetchone()[0]
            if schema == 0:
                with db:
                    db.execute('''
                        CREATE TABLE IF NOT EXISTS report (
                            key TEXT PRIMARY KEY, revision TEXT NOT NULL, source TEXT NOT NULL,
                            version TEXT NOT NULL, format_id TEXT NOT NULL, accessed INTEGER NOT NULL,
                            encoding TEXT NOT NULL, metadata TEXT NOT NULL, manifest TEXT NOT NULL, selected TEXT, hash_count INTEGER NOT NULL
                        )
                    ''')
                    db.execute('''
                        CREATE TABLE IF NOT EXISTS hash (
                            entry TEXT NOT NULL REFERENCES report(key) ON DELETE CASCADE,
                            location TEXT NOT NULL, algorithm TEXT NOT NULL, value TEXT NOT NULL,
                            PRIMARY KEY (entry, location, algorithm)
                        )
                    ''')
                    db.execute('PRAGMA user_version = 1')
            elif schema != _SCHEMA:
                raise DatabaseError('Unsupported ROM info cache schema')
            yield db

    def get(self: Self, key: str) -> ROMInfoEntry | None:
        '''Read a current filesystem entry and update its last-access time.'''
        return self.lookup(key)[1]

    def lookup(self: Self, key: str) -> tuple[str | None, ROMInfoEntry | None]:
        '''Return the observed revision and a usable entry, if any.

           Retain the revision of an invalid entry so rebuilding it cannot
           overwrite a row published after this lookup.
        '''
        if not self.__path.is_file():
            return None, None
        with self.__connect() as db, db:
            row = db.execute(
                'SELECT revision, version, format_id, encoding, metadata, manifest, selected, hash_count FROM report WHERE key = ?', (key,),
            ).fetchone()
            if row is None:
                return None, None
            revision, version, format_id, encoding, metadata, manifest, selected, hash_count = row
            try:
                required, dependencies, plugins, bindings = _decode_manifest(manifest)
                if not _dependencies_unchanged(dependencies, bindings):
                    return revision, None
                report, names, hashes = _decode_payload(db, key, encoding, metadata, selected, hash_count)
            except (OSError, ValueError, TypeError, RuntimeError):
                return revision, None
            db.execute('UPDATE report SET accessed = ? WHERE key = ?', (time_ns(), key))
            return revision, ROMInfoEntry(
                revision=revision, version=version, format_id=format_id, plugins=plugins, dependencies=dependencies,
                required=required, report=report, selected=names, hashes=hashes, bindings=bindings,
            )

    def put(self: Self, key: str, source: Path, entry: ROMInfoEntry, *, previous: str | None = None) -> None:
        '''Publish a complete entry if inputs and the observed cache revision still agree.

           Use the revision from lookup(), including None when the key was absent.
        '''
        if self.__max_entries < 1:
            return
        source = canonical_rom_info_path(source)
        required = tuple(dict.fromkeys(canonical_rom_info_path(path) for path in entry.required))
        dependencies = set()
        bindings = set(entry.bindings)
        for raw, fingerprint in entry.dependencies:
            path, state = _normalize_dependency(raw, fingerprint)
            dependencies.add((path, state))
            if (alias := raw.absolute()) != path:
                bindings.add((alias, path))
        observed = tuple(dependencies)
        aliases = tuple(bindings)
        manifest = _dump((
            tuple(map(str, required)),
            tuple((str(path), (str(value[0]), *value[1:]) if value is not None else None) for path, value in observed),
            entry.plugins,
            tuple((str(alias), str(path)) for alias, path in aliases),
        ))
        encoding, report = _encode_report(entry.report, self.__compression)
        with self.__connect() as db:
            with db:
                row = db.execute('SELECT revision FROM report WHERE key = ?', (key,)).fetchone()
                if (None if row is None else row[0]) != previous:
                    return
                if not _dependencies_unchanged(observed, aliases):
                    return
                db.execute('DELETE FROM report WHERE key = ?', (key,))
                db.execute(
                    'INSERT INTO report VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (
                        key, uuid4().hex, str(source), entry.version, entry.format_id, time_ns(), encoding,
                        report, manifest, None if entry.selected is None else _dump(entry.selected), len(entry.hashes),
                    ),
                )
                db.executemany(
                    'INSERT INTO hash VALUES (?, ?, ?, ?)',
                    ((key, _dump(location), algorithm, value) for (location, algorithm), value in entry.hashes.items()),
                )
            if db.execute('SELECT count(*) FROM report').fetchone()[0] > self.__max_entries:
                self.__prune(db)
                free_pages = db.execute('PRAGMA freelist_count').fetchone()[0]
                pages = db.execute('PRAGMA page_count').fetchone()[0]
                if free_pages * 10 >= pages:
                    db.execute('VACUUM')

    def __prune(self: Self, db: sqlite3.Connection) -> int:
        missing = []
        invalid = []
        with db:
            rows = db.execute('''
                SELECT key, source, encoding, metadata, manifest, selected, hash_count
                FROM report ORDER BY accessed, key
            ''').fetchall()
            for key, source, encoding, metadata, manifest, selected, hash_count in rows:
                try:
                    if not _source_exists(_path(source)):
                        missing.append((key,))
                        continue
                    required, dependencies, _, bindings = _decode_manifest(manifest)
                    if any(not _source_exists(path) for path in required):
                        missing.append((key,))
                    elif not _dependencies_unchanged(dependencies, bindings):
                        invalid.append((key,))
                    else:
                        _decode_payload(db, key, encoding, metadata, selected, hash_count)
                except (OSError, ValueError, TypeError, RuntimeError):
                    invalid.append((key,))
            db.executemany('DELETE FROM report WHERE key = ?', missing)
            db.executemany('DELETE FROM report WHERE key = ?', invalid)
            removed = len(missing) + len(invalid)
            overflow = len(rows) - self.__max_entries
            target = max(overflow, self.__max_entries // 100, 1) if overflow > 0 else 0
            evicted = max(0, target - removed)
            db.execute(
                'DELETE FROM report WHERE key IN (SELECT key FROM report ORDER BY accessed, key LIMIT ?)', (evicted,),
            )
        return removed + evicted

    def stat(self: Self) -> tuple[int, int]:
        '''Return the entry count and apparent database size.'''
        if not self.__path.is_file():
            return 0, 0
        with self.__connect() as db:
            count = db.execute('SELECT count(*) FROM report').fetchone()[0]
            return count, self.__path.stat().st_size

    def prune(self: Self) -> ROMInfoPruneResult:
        '''Remove missing sources and invalid entries, then evict live entries in LRU order and vacuum.'''
        if not self.__path.is_file():
            return ROMInfoPruneResult(removed=0, freed=0)
        with self.__connect() as db:
            before = self.__path.stat().st_size
            removed = self.__prune(db)
            db.execute('VACUUM')
            return ROMInfoPruneResult(removed=removed, freed=max(0, before - self.__path.stat().st_size))


__all__: Final = (
    'CachedHashes', 'HashLocation', 'ROMInfoCache', 'ROMInfoCompression', 'ROMInfoEntry',
    'ROMInfoPruneResult', 'canonical_rom_info_path',
)
