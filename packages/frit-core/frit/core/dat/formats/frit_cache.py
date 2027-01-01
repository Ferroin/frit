# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''frit DAT caches, which hold the parsed contents of another ROM database for fast loading.

   A cache is a directory holding the following files, all written by
   write_cache():

   - `header.json`: Minified JSON, written last. It is an object whose
     first key is `format`, set to FORMAT, followed by `metadata` (the
     DatabaseMetadata of the database), `fallback_name` (the name to use
     if the metadata does not name the database), `entries` (the number of
     entries), `chunk_size` (the largest number of entries in one chunk),
     and `source` (an object describing the database the cache was made
     from, or null). New headers may also hold a `match` summary of file
     sizes and whether the database has serial or whole-ROM identifiers.
   - `index.sqlite`: An SQLite database holding the lookup tables used
     for matching, which locate entries by the hashes, identifiers, sizes,
     serial numbers, and names of their files, as described for
     write_index(). Its `application_id` is INDEX_APPLICATION_ID, and its
     `meta` table records FORMAT as `format`, so that it can be identified
     on its own. Its `chunks` table holds Zstandard-compressed minified
     JSON arrays of entries as BLOBs, numbered from zero, each holding
     `chunk_size` entries except for the last, which may hold fewer.

   SQLite may also retain an `index.sqlite-journal` file after closing the index.

   Entries and metadata are stored as objects holding only the fields
   that do not have their default values, with enumerations stored as
   their values. Extra metadata is stored as JSON where possible; values
   that JSON cannot represent directly are tagged as described for
   encode_extra().'''

import re

from contextlib import closing, contextmanager
from threading import RLock
from typing import TYPE_CHECKING, cast, overload
lazy import json
lazy import os
lazy import sqlite3
lazy import weakref

lazy from base64 import b64decode, b64encode
lazy from compression import zstd
lazy from itertools import batched
lazy from threading import Lock

from frit.core.dat.base import FileDatabase, _DatabaseIndex, _MatchIndex
from frit.core.dat.lru import LRUCache
from frit.core.dat.match import DEFAULT_MIN_MATCH, DIRECT_IDENTIFIERS, RECORDED_IDENTIFIER_NAMES, MatchKind
lazy from frit.core.dat.types import MATCH_HASHES, DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, SupportStatus, info_mapping
lazy from frit.core.sqlite import connect
lazy from frit.core.types.format import InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from pathlib import Path
    from typing import Any, ClassVar, Final, Self

    from frit.core.dat.base import ROMDatabase
    from frit.core.dat.match import DatabaseMatch, MatchSubject
    from frit.core.types.file import ROBinary
    from frit.core.types.info import InfoDict, InfoProp

FORMAT: Final = 'frit-dat-cache-v1'
'''The value of the `format` key of the header of a cache.'''

HEADER: Final = 'header.json'
'''The name of the header file of a cache.'''

INDEX: Final = 'index.sqlite'
'''The name of the match index file of a cache.'''

INDEX_APPLICATION_ID: Final = 0x4652_4954
'''The SQLite `application_id` of the match index of a cache, `FRIT` in ASCII.'''

CHUNK_SIZE: Final = 100
'''The largest number of entries written to one chunk.'''

COMPRESSION_LEVEL: Final = 1
'''The Zstandard compression level used for the chunks.'''

DEFAULT_MEM_ENTRIES: Final = 16
'''The default largest number of chunks of a cache kept in memory at once.'''

_HEX: Final = re.compile(r'(?:[0-9a-f]{2})+')
_PROBE: Final = re.compile(rb'\A\s*\{\s*"format"\s*:\s*"' + re.escape(FORMAT.encode('ascii')) + rb'"')
_TAG_BYTES: Final = '$bytes'
_TAG_SET: Final = '$set'
_TAG_MAP: Final = '$map'
_MAX_HEADER_SIZES: Final = 512
# Each idle index holds one file descriptor, so this stays well below the common soft limit of 1024 open files.
_MAX_IDLE_INDEXES: Final = 256
_LOOKUP_BATCH_SIZE: Final = 128
_CHUNK_BATCH_SIZE: Final = 8

type _MatchSummary = tuple[frozenset[int] | range, bool, bool]


def _dump(value: object) -> bytes:
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def encode_extra(value: InfoProp) -> object:
    '''Convert an extra metadata value to a JSON-compatible value.

       Mappings with only string keys, none of which start with `$`, become
       objects, and other mappings become `{"$map": [[key, value], ...]}`.
       Lists and tuples become arrays, sets become `{"$set": [...]}`, and
       bytes become `{"$bytes": "<base64>"}`. Strings, numbers, booleans,
       and None are kept. Other values, including enumerations and
       subclasses of the types above, raise ValueError, since they cannot
       be restored.'''
    if value is None or type(value) in (bool, int, float, str):
        return value

    match value:
        case bytes():
            return {_TAG_BYTES: b64encode(value).decode('ascii')}
        case list() | tuple():
            return [encode_extra(x) for x in value]
        case set() | frozenset():
            return {_TAG_SET: [encode_extra(x) for x in value]}
        case dict() | frozendict():
            if all(isinstance(k, str) and not k.startswith('$') for k in value):
                return {k: encode_extra(v) for k, v in value.items()}

            return {_TAG_MAP: [[encode_extra(k), encode_extra(v)] for k, v in value.items()]}
        case _:
            raise ValueError(f'Cannot store a {type(value).__name__} in a DAT cache')


def decode_extra(value: object) -> InfoProp:
    '''Restore an extra metadata value converted by encode_extra().

       Arrays become tuples, sets become frozensets, and mappings become
       frozendicts, as used by frozen ROM database objects. Raises
       InvalidFormat if the value is not one that encode_extra() produces.'''
    if value is None or type(value) in (bool, int, float, str):
        return cast('InfoProp', value)

    if isinstance(value, list):
        return tuple(decode_extra(item) for item in value)

    if isinstance(value, dict):
        if len(value) == 1:
            tag, data = next(iter(value.items()))

            if tag == _TAG_BYTES and isinstance(data, str):
                try:
                    return b64decode(data, validate=True)
                except ValueError as exc:
                    raise InvalidFormat('Invalid Base64 in DAT cache extra metadata') from exc
            if tag == _TAG_SET and isinstance(data, list):
                return frozenset(decode_extra(item) for item in data)
            if tag == _TAG_MAP and isinstance(data, list):
                return frozendict(_extra_pair(pair) for pair in data)

        if all(isinstance(key, str) and not key.startswith('$') for key in value):
            return frozendict({key: decode_extra(item) for key, item in value.items()})

    raise InvalidFormat('Invalid value in DAT cache extra metadata')


def _extra_pair(pair: object) -> tuple[str | int, InfoProp]:
    if not isinstance(pair, list) or len(pair) != 2:
        raise InvalidFormat('A DAT cache extra metadata map entry must be a two-element array')

    key, value = pair
    return _key(decode_extra(key)), decode_extra(value)


def _key(value: InfoProp) -> str | int:
    if not isinstance(value, (str, int)):
        raise InvalidFormat(f'Extra metadata keys in a DAT cache must be strings or integers, got a {type(value).__name__}')

    return value


def _extra(mapping: Mapping[str, InfoProp]) -> dict[str, object]:
    return {k: encode_extra(v) for k, v in mapping.items()}


def _restore_extra(value: object) -> frozendict[str, InfoProp]:
    if not isinstance(value, dict):
        raise InvalidFormat('Extra metadata in a DAT cache must be an object')

    return frozendict({k: decode_extra(v) for k, v in value.items()})


def encode_item(item: EntryItem) -> dict[str, object]:
    '''Convert a file of an entry to a JSON-compatible object.'''
    ret: dict[str, object] = {'name': item.name}

    if item.size is not None:
        ret['size'] = item.size
    if item.hashes:
        ret['hashes'] = dict(item.hashes)
    if item.kind is not ItemKind.ROM:
        ret['kind'] = item.kind.value
    if item.dump_status is not DumpStatus.GOOD:
        ret['dump_status'] = item.dump_status.value
    if item.support is not None:
        ret['support'] = item.support.value
    if item.serial is not None:
        ret['serial'] = item.serial
    if item.extra:
        ret['extra'] = _extra(item.extra)

    return ret


def decode_item(value: Mapping[str, Any]) -> EntryItem:
    '''Restore a file of an entry converted by encode_item().'''
    return EntryItem(
        name=value['name'],
        size=value.get('size'),
        hashes=frozendict(value.get('hashes', {})),
        kind=ItemKind(value.get('kind', ItemKind.ROM.value)),
        dump_status=DumpStatus(value.get('dump_status', DumpStatus.GOOD.value)),
        support=SupportStatus(value['support']) if 'support' in value else None,
        serial=value.get('serial'),
        extra=_restore_extra(value.get('extra', {})),
    )


def encode_entry(entry: DatabaseEntry) -> dict[str, object]:
    '''Convert an entry to a JSON-compatible object.'''
    ret: dict[str, object] = {'name': entry.name}

    if entry.description is not None:
        ret['description'] = entry.description
    if entry.items:
        ret['items'] = [encode_item(item) for item in entry.items]
    if entry.parent is not None:
        ret['parent'] = entry.parent
    if entry.category is not None:
        ret['category'] = entry.category
    if entry.serials:
        ret['serials'] = sorted(entry.serials)
    if entry.identifiers:
        ret['identifiers'] = dict(entry.identifiers)
    if entry.support is not None:
        ret['support'] = entry.support.value
    if entry.extra:
        ret['extra'] = _extra(entry.extra)

    return ret


def decode_entry(value: Mapping[str, Any]) -> DatabaseEntry:
    '''Restore an entry converted by encode_entry().'''
    return DatabaseEntry(
        name=value['name'],
        description=value.get('description'),
        items=tuple(decode_item(item) for item in value.get('items', ())),
        parent=value.get('parent'),
        category=value.get('category'),
        serials=frozenset(value.get('serials', ())),
        identifiers=frozendict(value.get('identifiers', {})),
        support=SupportStatus(value['support']) if 'support' in value else None,
        extra=_restore_extra(value.get('extra', {})),
    )


_METADATA_FIELDS: Final = ('name', 'description', 'version', 'date', 'author', 'homepage', 'url', 'comment', 'category')


def encode_metadata(metadata: DatabaseMetadata) -> dict[str, object]:
    '''Convert the metadata of a database to a JSON-compatible object.'''
    ret: dict[str, object] = {k: getattr(metadata, k) for k in _METADATA_FIELDS if getattr(metadata, k) is not None}

    if metadata.extra:
        ret['extra'] = _extra(metadata.extra)

    return ret


def decode_metadata(value: Mapping[str, Any]) -> DatabaseMetadata:
    '''Restore the metadata of a database converted by encode_metadata().'''
    return DatabaseMetadata(
        **{k: value.get(k) for k in _METADATA_FIELDS},
        extra=_restore_extra(value.get('extra', {})),
    )


_INDEX_SCHEMA: Final = (
    'CREATE TABLE meta (key TEXT PRIMARY KEY NOT NULL, value NOT NULL) WITHOUT ROWID',
    'CREATE TABLE hash_names (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL)',
    'CREATE TABLE hashes (name INTEGER NOT NULL, value NOT NULL, entry INTEGER NOT NULL, item INTEGER NOT NULL, '
    'PRIMARY KEY (name, value, entry, item)) WITHOUT ROWID',
    'CREATE TABLE sizes (size INTEGER PRIMARY KEY)',
    'CREATE TABLE serials (serial TEXT NOT NULL, entry INTEGER NOT NULL, PRIMARY KEY (serial, entry)) WITHOUT ROWID',
    'CREATE TABLE names (name TEXT NOT NULL, entry INTEGER NOT NULL, PRIMARY KEY (name, entry)) WITHOUT ROWID',
)


def _index_value(value: str) -> str | bytes:
    '''Return a hash or identifier value as stored in a match index: bytes for lowercase hexadecimal strings, and otherwise as it is.

       Lowercase hexadecimal strings of whole bytes are stored as the bytes
       they encode, taking half the space. SQLite never treats text and
       blobs as equal, so this cannot make different values equal.'''
    return bytes.fromhex(value) if _HEX.fullmatch(value) else value


def write_index(index: _DatabaseIndex, path: Path, /, *, chunks: Iterable[tuple[int, bytes]]) -> None:
    '''Write the match lookup tables of a database to a new SQLite database at `path`.

       The database has the following tables, with the rows of each sorted
       by their keys:

       - `chunks`: The compressed entry chunks from `chunks`, as pairs of
         zero-based `id` and a `data` BLOB.
       - `meta`: `key` and `value` pairs, with `format` set to FORMAT, and
         `unsized` set to 1 if any non-disk file has one of the MATCH_HASHES
         and no size, and otherwise to 0. Older indexes may set it to 1 for
         any unsized file.
       - `hash_names`: The names of the hashes and identifiers recorded,
         as `name`, numbered by `id`.
       - `hashes`: The hashes and identifiers of files, as the `id` of
         their names in `hash_names` as `name`, their values as `value`,
         and the indexes of the entries and files they are recorded for as
         `entry` and `item`. Values that are lowercase hexadecimal strings
         of whole bytes are stored as the bytes they encode, and other
         values as text.
       - `sizes`: The sizes recorded for files, as `size`.
       - `serials`: Casefolded serial numbers of entries and their files,
         as `serial`, with the indexes of the entries as `entry`.
       - `names`: Casefolded names of entries and their files without
         extensions, as `name`, with the indexes of the entries as `entry`.

       The database is not written atomically, so it MUST be written where
       it is not used until it is complete, such as in a new cache
       directory before its header is written.'''
    ids = {name: n for n, name in enumerate(sorted(index.hash_names))}
    hashes = sorted(
        ((ids[name], _index_value(value), e, i) for (name, value), locations in index.hashes.items() for e, i in locations),
        key=lambda row: (row[0], isinstance(row[1], str), row[1], row[2], row[3]),
    )

    with closing(connect(path, isolation_level=None)) as db:
        db.execute(f'PRAGMA application_id = {INDEX_APPLICATION_ID}')
        db.execute('PRAGMA synchronous = OFF')
        db.execute('BEGIN')

        for statement in _INDEX_SCHEMA:
            db.execute(statement)

        db.executemany('INSERT INTO meta VALUES (?, ?)', (('format', FORMAT), ('unsized', int(index.unsized))))
        db.executemany('INSERT INTO hash_names VALUES (?, ?)', ((n, name) for name, n in ids.items()))
        db.executemany('INSERT INTO hashes VALUES (?, ?, ?, ?)', hashes)
        db.executemany('INSERT INTO sizes VALUES (?)', ((size,) for size in sorted(index.sizes)))
        db.executemany('INSERT INTO serials VALUES (?, ?)', _rows(index.serials))
        db.executemany('INSERT INTO names VALUES (?, ?)', _rows(index.names))
        db.execute('CREATE TABLE chunks (id INTEGER PRIMARY KEY, data BLOB NOT NULL)')
        db.executemany('INSERT INTO chunks VALUES (?, ?)', chunks)

        db.execute('COMMIT')


def _rows(table: Mapping[str, Sequence[int]]) -> Iterator[tuple[str, int]]:
    '''Return the rows of a table of entry indexes by key, sorted.'''
    return ((key, e) for key in sorted(table) for e in table[key])


class _SQLiteIndex(_MatchIndex):
    '''The match index of a cache, looked up in its SQLite database as needed.

       Each lookup is only done once, as matching looks up the same values
       to find the entries to read and again to match them. An instance is
       not meant to be used from several threads at once, and its
       connection MUST be closed with close() once it is no longer needed.'''
    __slots__ = (
        '__db',
        '__hash_ids',
        '__hash_names',
        '__locations',
        '__names',
        '__serials',
        '__sizes',
        '__unsized',
    )

    def __init__(self: Self, path: Path, /, *, reusable: bool = False) -> None:
        # The index is never changed once its cache is complete, so SQLite does not need to lock it or check for changes.
        self.__db = connect(
            f'{path.absolute().as_uri()}?mode=ro&immutable=1', uri=True, read_only=True, check_same_thread=not reusable,
        )

        try:
            application_id = self.__db.execute('PRAGMA application_id').fetchone()[0]
            meta = dict(self.__db.execute('SELECT key, value FROM meta'))

            if application_id != INDEX_APPLICATION_ID or meta.get('format') != FORMAT or meta.get('unsized') not in (0, 1):
                raise InvalidFormat(f'{path} is not a valid {FORMAT} match index')

            self.__unsized = bool(meta['unsized'])
            self.__hash_ids: dict[str, int] = dict(self.__db.execute('SELECT name, id FROM hash_names'))
            self.__hash_names = frozenset(self.__hash_ids)
        except BaseException:
            self.__db.close()
            raise

        self.__sizes: dict[int, bool] = {}
        self.__locations: dict[tuple[str, str], tuple[tuple[int, int], ...]] = {}
        self.__serials: dict[str, tuple[int, ...]] = {}
        self.__names: dict[str, tuple[int, ...]] = {}

    def close(self: Self) -> None:
        '''Close the connection to the index.'''
        self.__db.close()

    def chunk(self: Self, number: int, /) -> bytes:
        '''Read the compressed bytes of a chunk stored in the index.'''
        row = self.__db.execute('SELECT data FROM chunks WHERE id = ?', (number,)).fetchone()
        if row is None or not isinstance(row[0], bytes):
            raise InvalidFormat(f'Missing or invalid DAT cache chunk {number}')
        return row[0]

    def chunks(self: Self, numbers: Sequence[int], /) -> dict[int, bytes]:
        '''Read a bounded group of compressed chunks.'''
        chunks = dict(self.__select('SELECT id, data FROM chunks WHERE id IN ({})', numbers))
        for number in numbers:
            if not isinstance(chunks.get(number), bytes):
                raise InvalidFormat(f'Missing or invalid DAT cache chunk {number}')
        return chunks

    def __select(
        self: Self, query: str, values: Sequence[int | str], /,
    ) -> sqlite3.Cursor:
        # Callers provide fixed SQL. Only the count of bound parameters is interpolated.
        return self.__db.execute(query.format(','.join('?' for _ in values)), values)

    def prefetch(self: Self, subjects: Sequence[MatchSubject], minimum: MatchKind, /) -> None:
        '''Populate the scalar lookup caches for a batch, including misses.

           The identifiers that are only looked for if others are not found
           are looked up last, and only for the ROMs that need them.'''
        if not self.unsized:
            self.prefetch_sizes({view.size for subject in subjects for view in subject.views})

        self.prefetch_locations(key for subject in subjects for key in self.hash_keys(subject, minimum))
        self.prefetch_fallback(subjects, minimum)

        serials = {serial.casefold() for subject in subjects if (serial := subject.serial) is not None}
        self.__prefetch_entries(
            serials, self.__serials, 'SELECT serial, entry FROM serials WHERE serial IN ({}) ORDER BY serial, entry',
        )

        if minimum <= MatchKind.NAME:
            names = {subject.rom.path.stem.casefold() for subject in subjects}
            self.__prefetch_entries(
                names, self.__names, 'SELECT name, entry FROM names WHERE name IN ({}) ORDER BY name, entry',
            )

    def prefetch_sizes(self: Self, sizes: Iterable[int], /) -> None:
        '''Populate the cache of has_size() for a batch, including misses.'''
        for group in batched({size for size in sizes if size not in self.__sizes}, _LOOKUP_BATCH_SIZE):
            found = set(_column(self.__select('SELECT size FROM sizes WHERE size IN ({})', group)))
            self.__sizes.update((size, size in found) for size in group)

    def prefetch_fallback(self: Self, subjects: Sequence[MatchSubject], minimum: MatchKind, /) -> None:
        '''Populate the caches for only the fallback_keys() of a batch, including misses.'''
        first = (
            key for subject in subjects for name in DIRECT_IDENTIFIERS
            if len(order := subject.identifier_order(name, minimum)) > 1 for key in self.identifier_keys(subject, order[0])
        )
        self.prefetch_locations(first)
        self.prefetch_locations(key for subject in subjects for key in self.fallback_keys(subject, minimum))

    def prefetch_locations(self: Self, keys: Iterable[tuple[str, str]], /) -> None:
        '''Populate the cache of locations() for a batch of names in `hash_names` with values, including misses.'''
        for group in batched(dict.fromkeys(key for key in keys if key not in self.__locations), _LOOKUP_BATCH_SIZE):
            # The request ordinals map rows back to their original Python keys,
            # which may encode as SQLite TEXT or BLOB values.
            values = tuple(value for i, (name, digest) in enumerate(group) for value in (i, self.__hash_ids[name], _index_value(digest)))
            placeholders = ','.join('(?,?,?)' for _ in group)
            query = (
                'WITH wanted(ord, name, value) AS (VALUES {}) '
                'SELECT wanted.ord, hashes.entry, hashes.item FROM wanted '
                'CROSS JOIN hashes ON hashes.name = wanted.name AND hashes.value = wanted.value '
                'ORDER BY wanted.ord, hashes.entry, hashes.item'
            )
            hits: list[list[tuple[int, int]]] = [[] for _ in group]
            for i, entry, item in self.__db.execute(query.format(placeholders), values):
                hits[i].append((entry, item))
            self.__locations.update((key, tuple(rows)) for key, rows in zip(group, hits, strict=True))

    def __prefetch_entries(self: Self, keys: set[str], cache: dict[str, tuple[int, ...]], query: str, /) -> None:
        for group in batched(keys, _LOOKUP_BATCH_SIZE):
            entries: dict[str, list[int]] = {key: [] for key in group}
            for key, entry in self.__select(query, group):
                entries[key].append(entry)
            cache.update((key, tuple(rows)) for key, rows in entries.items())

    def reset(self: Self) -> None:
        '''Discard lookups for the finished match before returning this connection to the pool.'''
        self.__sizes.clear()
        self.__locations.clear()
        self.__serials.clear()
        self.__names.clear()

    @property
    def hash_names(self: Self) -> frozenset[str]:
        return self.__hash_names

    @property
    def unsized(self: Self) -> bool:
        return self.__unsized

    def without_crc32(self: Self) -> tuple[tuple[int, int], ...]:
        '''Return the indexes of the entries and files recorded with one of the MATCH_HASHES, but without a CRC32.'''
        names = tuple(self.__hash_ids[name] for name in MATCH_HASHES if name in self.__hash_ids and name != 'crc32')

        # SQLite IDs start at 0 here, so -1 stands for a CRC32 that no file has.
        return tuple(self.__db.execute(
            f'SELECT entry, item FROM hashes WHERE name IN ({",".join("?" for _ in names)}) '  # noqa: S608 # nosec B608
            'EXCEPT SELECT entry, item FROM hashes WHERE name = ?',
            (*names, self.__hash_ids.get('crc32', -1)),
        ))

    def has_size(self: Self, size: int, /) -> bool:
        if size not in self.__sizes:
            self.__sizes[size] = self.__db.execute('SELECT 1 FROM sizes WHERE size = ?', (size,)).fetchone() is not None

        return self.__sizes[size]

    def locations(self: Self, name: str, value: str, /) -> Sequence[tuple[int, int]]:
        key = (name, value)

        if key not in self.__locations:
            hash_id = self.__hash_ids.get(name)
            self.__locations[key] = () if hash_id is None else tuple(self.__db.execute(
                'SELECT entry, item FROM hashes WHERE name = ? AND value = ? ORDER BY entry, item', (hash_id, _index_value(value)),
            ))

        return self.__locations[key]

    def serial_entries(self: Self, serial: str, /) -> Sequence[int]:
        if serial not in self.__serials:
            self.__serials[serial] = _column(self.__db.execute('SELECT entry FROM serials WHERE serial = ? ORDER BY entry', (serial,)))

        return self.__serials[serial]

    def name_entries(self: Self, name: str, /) -> Sequence[int]:
        if name not in self.__names:
            self.__names[name] = _column(self.__db.execute('SELECT entry FROM names WHERE name = ? ORDER BY entry', (name,)))

        return self.__names[name]


def _column(rows: Iterable[tuple[int]]) -> tuple[int, ...]:
    return tuple(row[0] for row in rows)


# A connection is checked out to at most one caller at a time. Keeping a fixed
# number of idle readers avoids reserving one descriptor per DAT per thread.
_IDLE_INDEXES: Final[dict[tuple[int, object], _SQLiteIndex]] = {}
# Re-entrant because _release_index() runs as a finalizer, which garbage collection can run in a thread that already
# holds this lock.
_IDLE_INDEXES_LOCK: Final = RLock()


def _release_index(token: object, release: Callable[[], None]) -> None:
    '''Close a database's idle index before releasing its disk-cache reader lock.'''
    key = (os.getpid(), token)
    with _IDLE_INDEXES_LOCK:
        index = _IDLE_INDEXES.pop(key, None)

    try:
        if index is not None:
            index.close()
    finally:
        release()


def _match_summary(index: _DatabaseIndex) -> dict[str, object]:
    '''Describe a match index without materializing a large size table in the header.'''
    sizes = index.sizes
    return {
        'identifier': not index.hash_names.isdisjoint(RECORDED_IDENTIFIER_NAMES),
        'serial': bool(index.serials),
        'sizes': sorted(sizes) if not index.unsized and len(sizes) <= _MAX_HEADER_SIZES else None,
        'size_range': (min(sizes), max(sizes)) if not index.unsized and len(sizes) > _MAX_HEADER_SIZES else None,
    }


def _read_match_summary(summary: object) -> _MatchSummary | None:
    '''Return a usable optional summary, falling back to index lookups for earlier headers.'''
    if not isinstance(summary, dict):
        return None

    identifier, serial = summary.get('identifier'), summary.get('serial')
    if type(identifier) is not bool or type(serial) is not bool:
        return None

    sizes, bounds = summary.get('sizes'), summary.get('size_range')
    if isinstance(sizes, list) and bounds is None and all(type(size) is int and size >= 0 for size in sizes):
        return frozenset(sizes), identifier, serial
    if sizes is None and isinstance(bounds, list) and len(bounds) == 2 and all(type(size) is int for size in bounds):
        first, last = bounds
        if 0 <= first <= last:
            return range(first, last + 1), identifier, serial

    return None


def write_cache(
    database: ROMDatabase, directory: Path, /, *, source: Mapping[str, str | None] | None = None,
) -> Path:
    '''Write a cache of a database to a new directory, and return the path of its header.

       `source` is recorded in the header to describe the database the
       cache was made from. Compressed chunks are stored in the match
       index. Every entry of the database is read. The header is written
       last, so a cache whose header is missing is incomplete.

       Raises ValueError if the database holds extra metadata that cannot
       be stored, as described for encode_extra().'''
    directory.mkdir(parents=True)
    entries = tuple(database)

    def chunks() -> Iterator[tuple[int, bytes]]:
        for number, start in enumerate(range(0, len(entries), CHUNK_SIZE)):
            data = _dump([encode_entry(entry) for entry in entries[start:start + CHUNK_SIZE]])
            yield number, zstd.compress(data, level=COMPRESSION_LEVEL)

    index = _DatabaseIndex.build(entries)
    write_index(index, directory / INDEX, chunks=chunks())

    header = directory / HEADER
    header.write_bytes(_dump({
        'format': FORMAT,
        'metadata': encode_metadata(database.metadata),
        'fallback_name': database._fallback_name,
        'entries': len(entries),
        'chunk_size': CHUNK_SIZE,
        'source': None if source is None else dict(source),
        'match': _match_summary(index),
    }))

    return header


def chunk_count(entries: int, chunk_size: int) -> int:
    '''Return the number of chunks holding a number of entries.'''
    return -(-entries // chunk_size)


class DATCache(
    FileDatabase,
    name='frit DAT cache',
    id=FORMAT,
    file_extensions=frozenset({'.json'}),
    internal=True,
):
    '''A frit DAT cache, loaded from its header.

       Only the header is read when the cache is loaded. Chunks are read
       from the match index the first time an entry in
       them is needed, and at most `mem_entries` chunks are kept in memory
       at once, discarding the least recently used first. A `mem_entries`
       of None keeps every chunk that has been read.

       Matching looks up the values of the ROM in the match index, and
       then reads only the chunks holding entries that the index shows may
       match. Chunks already in memory are checked before any other chunk
       is read.

       Caches are only read from the filesystem, not from archives, so
       their headers are opened without detecting container formats.'''
    __slots__ = (
        '__chunk_size',
        '__chunks',
        '__count',
        '__index_token',
        '__match_summary',
        '__fallback',
        '__sizes_lock',
        '__sizes_without_crc32',
        '__source',
        '__weakref__',
    )

    FILESYSTEM_ONLY: ClassVar[bool] = True

    def __init__(self: Self, path: Path, /, *, mem_entries: int | None = DEFAULT_MEM_ENTRIES, **kwargs: Any) -> None:
        self.__chunks: LRUCache[int, tuple[DatabaseEntry, ...]] = LRUCache(mem_entries)
        self.__index_token: object | None = None
        self.__sizes_lock = Lock()
        self.__sizes_without_crc32: frozenset[int] | None = None
        super().__init__(path, **kwargs)

    @classmethod
    def _probe(cls: type[DATCache], head: bytes) -> bool:
        return _PROBE.match(head) is not None

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        try:
            header = json.loads(file.read())
            entries = header['entries']
            chunk_size = header['chunk_size']
            source = header['source']
            fallback = header.get('fallback_name')

            if header['format'] != FORMAT or type(entries) is not int or type(chunk_size) is not int or entries < 0 or chunk_size < 1:
                raise InvalidFormat(f'{self.path} is not a valid {FORMAT} header')

            if source is not None and not (isinstance(source, dict) and all(v is None or isinstance(v, str) for v in source.values())):
                raise InvalidFormat(f'The source in {self.path} is not valid')

            metadata = decode_metadata(header['metadata'])
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise InvalidFormat(f'{self.path} is not a valid {FORMAT} header: {exc}') from exc

        self.__count: int = entries
        self.__chunk_size: int = chunk_size
        self.__source = None if source is None else frozendict(source)
        self.__fallback = fallback if isinstance(fallback, str) else None
        self.__match_summary = _read_match_summary(header.get('match'))
        return metadata

    @property
    def source(self: Self) -> frozendict[str, str | None] | None:
        '''The description of the database the cache was made from, as passed to write_cache().'''
        return self.__source

    @property
    def mem_entries(self: Self) -> int | None:
        '''The largest number of chunks kept in memory at once, or None if there is no limit.'''
        return self.__chunks.capacity

    @property
    def chunk_size(self: Self) -> int:
        return self.__chunk_size

    def __read_chunk(self: Self, number: int, index: _SQLiteIndex | None) -> bytes:
        if index is not None:
            return index.chunk(number)
        with self._open_index() as reader:
            return reader.chunk(number)

    def __load_chunk(
        self: Self, number: int, index: _SQLiteIndex | None = None, compressed: bytes | None = None,
    ) -> tuple[DatabaseEntry, ...]:
        try:
            data = json.loads(zstd.decompress(self.__read_chunk(number, index) if compressed is None else compressed))
        except (zstd.ZstdError, ValueError) as exc:
            raise InvalidFormat(f'Chunk {number} of {self.path.parent} is not a valid {FORMAT} chunk: {exc}') from exc
        expected = min(self.chunk_size, len(self) - number * self.chunk_size)

        if not isinstance(data, list) or len(data) != expected:
            raise InvalidFormat(f'Chunk {number} of {self.path.parent} does not match its header')

        try:
            return tuple(decode_entry(entry) for entry in data)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise InvalidFormat(f'Chunk {number} of {self.path.parent} is not valid: {exc}') from exc

    def __chunk(self: Self, number: int, index: _SQLiteIndex | None = None) -> tuple[DatabaseEntry, ...]:
        return self.__chunks.get(number, lambda: self.__load_chunk(number, index))

    def _entry(self: Self, index: int, /) -> DatabaseEntry:
        number, position = divmod(index, self.chunk_size)
        return self.__chunk(number)[position]

    def __len__(self: Self) -> int:
        return self.__count

    @overload
    def __getitem__(self: Self, index: int) -> DatabaseEntry: ...

    @overload
    def __getitem__(self: Self, index: slice) -> tuple[DatabaseEntry, ...]: ...

    def __getitem__(self: Self, index: int | slice) -> DatabaseEntry | tuple[DatabaseEntry, ...]:
        if isinstance(index, slice):
            return tuple(self._entry(i) for i in range(*index.indices(len(self))))

        if index < 0:
            index += len(self)

        if not 0 <= index < len(self):
            raise IndexError(index)

        return self._entry(index)

    def __iter__(self: Self) -> Iterator[DatabaseEntry]:
        numbers = range(chunk_count(len(self), self.chunk_size))
        if numbers:
            with self._open_index() as index:
                for number in numbers:
                    yield from self.__chunk(number, index)

    def stream(self: Self) -> Iterator[DatabaseEntry]:
        numbers = range(chunk_count(len(self), self.chunk_size))
        if numbers:
            with self._open_index() as index:
                for number in numbers:
                    chunk = self.__chunks.peek(number)
                    yield from self.__load_chunk(number, index) if chunk is None else chunk

    def entries_named(self: Self, name: str) -> tuple[DatabaseEntry, ...]:
        return tuple(entry for entry in self if entry.name == name)

    @property
    def recorded_hashes(self: Self) -> frozenset[str]:
        with self._open_index() as index:
            return index.hash_names

    @property
    def _entries(self: Self) -> tuple[DatabaseEntry, ...]:
        '''Every entry of the cache. This reads every chunk, and the entries are not kept.'''
        return tuple(self)

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        '''Return all entries, reading every chunk. The header itself is not needed.'''
        return tuple(self)

    @property
    def _fallback_name(self: Self) -> str:
        return super()._fallback_name if self.__fallback is None else self.__fallback

    def _retain_index(self: Self, release: Callable[[], None], /) -> None:
        '''Allow reuse while the cache directory is protected by a reader lock.

           Called only by the owners of such locks, DiskCache and the parsed
           collections of database plugins, before they share the instance
           with callers. The cache directory remains immutable until
           `release` is called.'''
        token = object()
        weakref.finalize(self, _release_index, token, release)
        self.__index_token = token

    @contextmanager
    def _open_index(self: Self) -> Iterator[_SQLiteIndex]:
        '''Borrow an index for one match. Raise InvalidFormat if it is invalid.'''
        token = self.__index_token
        key = None if token is None else (os.getpid(), token)
        index = None
        if key is not None:
            with _IDLE_INDEXES_LOCK:
                index = _IDLE_INDEXES.pop(key, None)

        try:
            if index is None:
                index = _SQLiteIndex(self.path.parent / INDEX, reusable=key is not None)
            yield index
            if key is not None:
                index.reset()
                with _IDLE_INDEXES_LOCK:
                    if key not in _IDLE_INDEXES and len(_IDLE_INDEXES) < _MAX_IDLE_INDEXES:
                        _IDLE_INDEXES[key] = index
                        index = None
        except sqlite3.Error as exc:
            raise InvalidFormat(f'The match index of {self.path.parent} is not valid: {exc}') from exc
        finally:
            if index is not None:
                index.close()

    def _can_match(self: Self, subject: MatchSubject, minimum: MatchKind, /) -> bool:
        '''Return False if the header rules out every permitted kind of match.'''
        summary = self.__match_summary
        if summary is None or minimum <= MatchKind.NAME:
            return True

        sizes, identifier, serial = summary
        if minimum <= MatchKind.IDENTIFIER and (identifier or (serial and subject.serial is not None)):
            return True

        if not subject.hashes:
            return False

        check_disks = minimum <= MatchKind.DERIVED and 'sha1' in subject.hashes
        return any(view.size in sizes or (check_disks and view.disk_sha1 is not None) for view in subject.views)

    def match_subject(self: Self, subject: MatchSubject, /, *, minimum: MatchKind = DEFAULT_MIN_MATCH) -> tuple[DatabaseMatch, ...]:
        '''Match a ROM as described for frit.core.dat.base.ROMDatabase.match_subject(), reading only the chunks that may match.

           The entries that the match index shows may match are taken from
           the chunks already in memory first, and the remaining chunks are
           then read one at a time.'''
        # Only use the summary for caches held immutable by a reader lock, as described for _retain_index().
        if self.__index_token is not None and not self._can_match(subject, minimum):
            return ()

        with self._open_index() as index:
            found = self.__candidate_entries(index.candidates(subject, minimum), index)
            return self._match_entries(subject, minimum, index, found.__getitem__)

    def match_subjects(
        self: Self, subjects: Sequence[MatchSubject], /, *, minimum: MatchKind = DEFAULT_MIN_MATCH,
    ) -> tuple[tuple[DatabaseMatch, ...], ...]:
        '''Match prepared ROMs, sharing index queries and candidate chunks across the batch.'''
        if len(subjects) < 2:
            return super().match_subjects(subjects, minimum=minimum)

        positions = [
            i for i, subject in enumerate(subjects)
            if self.__index_token is None or self._can_match(subject, minimum)
        ]
        matches: list[tuple[DatabaseMatch, ...]] = [()] * len(subjects)
        if positions:
            with self._open_index() as index:
                found = self.__match_batch(tuple(subjects[i] for i in positions), minimum, index)
            for i, result in zip(positions, found, strict=True):
                matches[i] = result
        return tuple(matches)

    def __match_batch(
        self: Self, subjects: Sequence[MatchSubject], minimum: MatchKind, index: _SQLiteIndex, /,
    ) -> tuple[tuple[DatabaseMatch, ...], ...]:
        '''Match prepared ROMs using an open index. What has already been looked up in it is not looked up again.'''
        index.prefetch(subjects, minimum)
        candidates = frozenset().union(*(index.candidates(subject, minimum) for subject in subjects))
        found = self.__candidate_entries(candidates, index, batch=True)
        return tuple(self._match_entries(subject, minimum, index, found.__getitem__) for subject in subjects)

    def _match_fallback(
        self: Self, subjects: Sequence[MatchSubject], minimum: MatchKind, /,
    ) -> tuple[tuple[DatabaseMatch, ...] | None, ...]:
        '''Match ROMs as described for frit.core.dat.base.ROMDatabase._match_fallback(), sharing index queries across the batch.'''
        matches: list[tuple[DatabaseMatch, ...] | None] = [None] * len(subjects)
        summary = self.__match_summary
        # As for match_subject(), the summary is only used for caches held immutable by a reader lock.
        if self.__index_token is not None and summary is not None and not summary[1]:
            return tuple(matches)
        if not self._records_fallback(subjects, minimum):
            return tuple(matches)

        with self._open_index() as index:
            index.prefetch_fallback(subjects, minimum)
            positions = [
                i for i, subject in enumerate(subjects) if any(index.locations(*key) for key in index.fallback_keys(subject, minimum))
            ]
            results = self.__match_batch(tuple(subjects[i] for i in positions), minimum, index) if positions else ()

        for i, result in zip(positions, results, strict=True):
            matches[i] = result
        return tuple(matches)

    def _match_headerless(
        self: Self, subjects: Sequence[MatchSubject], minimum: MatchKind, /,
    ) -> tuple[tuple[DatabaseMatch, ...], ...]:
        matches: list[tuple[DatabaseMatch, ...]] = [()] * len(subjects)
        summary = self.__match_summary
        sizes = None if self.__index_token is None or summary is None else summary[0]
        positions = [
            i for i, subject in enumerate(subjects)
            if any(sizes is None or view.size in sizes for view in subject.headerless_views)
        ]
        if positions:
            with self._open_index() as index:
                if not index.unsized:
                    index.prefetch_sizes(view.size for i in positions for view in subjects[i].headerless_views)
                    positions = [i for i in positions if any(index.has_size(view.size) for view in subjects[i].headerless_views)]
                if positions:
                    results = self.__match_batch(tuple(subjects[i].with_headerless() for i in positions), minimum, index)
                    for i, result in zip(positions, results, strict=True):
                        matches[i] = result
        return tuple(matches)

    def _match_untrimmed(self: Self, subjects: Sequence[MatchSubject], /) -> tuple[tuple[DatabaseMatch, ...], ...]:
        '''Match ROMs as described for frit.core.dat.base.ROMDatabase._match_untrimmed(), sharing index queries across the batch.'''
        matches: list[tuple[DatabaseMatch, ...]] = [()] * len(subjects)
        summary = self.__match_summary
        # As for match_subject(), the summary is only used for caches held immutable by a reader lock.
        sizes = None if self.__index_token is None or summary is None else summary[0]
        positions = [
            i for i, subject in enumerate(subjects)
            if any(sizes is None or padding.size in sizes for padding in subject.candidates)
        ]

        if not positions:
            return tuple(matches)

        with self._open_index() as index:
            positions = [i for i in positions if self._can_prove_padding(subjects[i], index.hash_names)]
            index.prefetch_sizes(padding.size for i in positions for padding in subjects[i].candidates)
            positions = [i for i in positions if any(index.has_size(padding.size) for padding in subjects[i].candidates)]

            if not index.unsized:
                index.prefetch_sizes(view.size for i in positions for view in subjects[i].views)

            keys = {i: tuple(key for view in subjects[i].views for key in index.view_hash_keys(view)) for i in positions}
            index.prefetch_locations(key for group in keys.values() for key in group)
            stored = self.__candidate_entries(
                frozenset(e for group in keys.values() for key in group for e, _ in index.locations(*key)), index, batch=True,
            )
            unmatched = {i: self._unmatched_paddings(subjects[i], index, stored.__getitem__) for i in positions}

            if 'crc32' in index.hash_names:
                index.prefetch_locations(
                    ('crc32', crc32) for i, paddings in unmatched.items() for padding in paddings
                    if (crc32 := subjects[i].candidate_crc32(padding)) is not None
                )

            restored = {}

            for i, paddings in unmatched.items():
                if paddings := self._possible_paddings(subjects[i], paddings, index, lambda: self.__get_sizes_without_crc32(index)):
                    restored[i] = subjects[i].with_candidates(paddings)

            if restored:
                for i, result in zip(restored, self.__match_batch(tuple(restored.values()), MatchKind.PARTIAL, index), strict=True):
                    matches[i] = result

        return tuple(matches)

    def __get_sizes_without_crc32(self: Self, index: _SQLiteIndex, /) -> frozenset[int]:
        '''Return the `sizes_without_crc32` described for frit.core.dat.base._DatabaseIndex, which are found out once.

           The entries read for this are not kept in memory.'''
        if (known := self.__sizes_without_crc32) is not None:
            return known

        with self.__sizes_lock:
            if self.__sizes_without_crc32 is None:
                by_chunk: dict[int, list[tuple[int, int]]] = {}

                for entry, item in index.without_crc32():
                    number, position = divmod(entry, self.chunk_size)
                    by_chunk.setdefault(number, []).append((position, item))

                sizes = set()

                for number in sorted(by_chunk):
                    chunk = self.__chunks.peek(number)

                    if chunk is None:
                        chunk = self.__load_chunk(number, index)

                    for position, i in by_chunk[number]:
                        found = chunk[position].items[i]

                        if found.kind is not ItemKind.DISK and found.size is not None:
                            sizes.add(found.size)

                self.__sizes_without_crc32 = frozenset(sizes)

            return self.__sizes_without_crc32

    def __candidate_entries(
        self: Self, candidates: frozenset[int], index: _SQLiteIndex, /, *, batch: bool = False,
    ) -> dict[int, DatabaseEntry]:
        by_chunk: dict[int, list[int]] = {}
        for entry in candidates:
            by_chunk.setdefault(entry // self.chunk_size, []).append(entry)

        found: dict[int, DatabaseEntry] = {}
        missing = []
        for number in sorted(by_chunk, key=lambda n: (n not in self.__chunks, n)):
            if number not in self.__chunks and batch:
                missing.append(number)
                continue
            chunk = self.__chunk(number, index)
            found.update((entry, chunk[entry % self.chunk_size]) for entry in by_chunk[number])

        for numbers in batched(missing, _CHUNK_BATCH_SIZE):
            compressed = index.chunks(numbers)
            for number in numbers:
                chunk = self.__chunks.get(number, lambda: self.__load_chunk(number, index, compressed[number]))
                found.update((entry, chunk[entry % self.chunk_size]) for entry in by_chunk[number])
        return found

    @property
    def info(self: Self) -> InfoDict:
        return {
            **super().info,
            'source': None if self.source is None else info_mapping(self.source),
        }


#: The formats provided by this module.
FORMATS: Final = (
    DATCache,
)

__all__: Final = (
    'CHUNK_SIZE',
    'DEFAULT_MEM_ENTRIES',
    'FORMAT',
    'HEADER',
    'INDEX',
    'INDEX_APPLICATION_ID',
    'DATCache',
    'chunk_count',
    'decode_entry',
    'decode_extra',
    'decode_item',
    'decode_metadata',
    'encode_entry',
    'encode_extra',
    'encode_item',
    'encode_metadata',
    'write_cache',
    'write_index',
)
