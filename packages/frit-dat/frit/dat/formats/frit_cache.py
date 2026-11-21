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
     from, or null).
   - `index.json.zst`: Zstandard-compressed minified JSON holding the
     lookup tables used for matching, which locate entries by the hashes,
     identifiers, sizes, serial numbers, and names of their files.
   - `entries-NNNNN.json.zst`: Zstandard-compressed minified JSON arrays
     of entries, numbered from zero, each holding `chunk_size` entries
     except for the last, which may hold fewer.

   Entries and metadata are stored as objects holding only the fields
   that do not have their default values, with enumerations stored as
   their values. Extra metadata is stored as JSON where possible; values
   that JSON cannot represent directly are tagged as described for
   encode_extra().'''

import json
import re

from typing import TYPE_CHECKING, cast, overload
lazy from base64 import b64decode, b64encode
lazy from compression import zstd
lazy from pathlib import Path

from frit.dat.base import FileDatabase, _DatabaseIndex
from frit.dat.lru import LRUCache
from frit.dat.match import MatchKind
lazy from frit.core.types.format import InvalidFormat
lazy from frit.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, SupportStatus, info_mapping

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import Any, Final, Self

    from frit.core.types.file import ROBinary
    from frit.core.types.info import InfoDict, InfoProp
    from frit.dat.base import ROMDatabase
    from frit.dat.match import DatabaseMatch, MatchSubject

FORMAT: Final = 'frit-dat-cache-v0'
'''The value of the `format` key of the header of a cache.'''

HEADER: Final = 'header.json'
'''The name of the header file of a cache.'''

INDEX: Final = 'index.json.zst'
'''The name of the match index file of a cache.'''

CHUNK_SIZE: Final = 100
'''The largest number of entries written to one chunk file.'''

COMPRESSION_LEVEL: Final = 1
'''The Zstandard compression level used for the index and chunk files.'''

DEFAULT_MEM_ENTRIES: Final = 16
'''The default largest number of chunks of a cache kept in memory at once.'''

_PROBE: Final = re.compile(rb'\A\s*\{\s*"format"\s*:\s*"' + re.escape(FORMAT.encode('ascii')) + rb'"')
_TAG_BYTES: Final = '$bytes'
_TAG_SET: Final = '$set'
_TAG_MAP: Final = '$map'


def chunk_name(number: int) -> str:
    '''Return the name of the chunk file with the given number.'''
    return f'entries-{number:05d}.json.zst'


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
    if isinstance(value, list):
        return tuple(decode_extra(x) for x in value)

    if isinstance(value, dict):
        if len(value) == 1:
            tag, data = next(iter(value.items()))

            if tag == _TAG_BYTES and isinstance(data, str):
                return b64decode(data)
            if tag == _TAG_SET and isinstance(data, list):
                return frozenset(decode_extra(x) for x in data)
            if tag == _TAG_MAP and isinstance(data, list):
                return frozendict({_key(decode_extra(k)): decode_extra(v) for k, v in data})

        return frozendict({str(k): decode_extra(v) for k, v in value.items()})

    # JSON values other than arrays and objects are strings, numbers, booleans, and null, which are restored as they are.
    return cast('InfoProp', value)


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


def encode_index(index: _DatabaseIndex) -> dict[str, object]:
    '''Convert the match lookup tables of a database to a JSON-compatible object.'''
    hashes: dict[str, dict[str, list[list[int]]]] = {}

    for (name, value), locations in index.hashes.items():
        hashes.setdefault(name, {})[value] = [[e, i] for e, i in locations]

    return {
        'hashes': hashes,
        'sizes': sorted(index.sizes),
        'unsized': index.unsized,
        'serials': index.serials,
        'names': index.names,
    }


def decode_index(value: Mapping[str, Any]) -> _DatabaseIndex:
    '''Restore the match lookup tables of a database converted by encode_index().'''
    hashes = {
        (name, hash_value): [(e, i) for e, i in locations]
        for name, values in value['hashes'].items()
        for hash_value, locations in values.items()
    }

    return _DatabaseIndex(
        hashes=hashes,
        hash_names=frozenset(value['hashes']),
        sizes=frozenset(value['sizes']),
        unsized=bool(value['unsized']),
        serials=dict(value['serials']),
        names=dict(value['names']),
    )


def write_cache(database: ROMDatabase, directory: Path, /, *, source: Mapping[str, str | None] | None = None) -> Path:
    '''Write a cache of a database to a new directory, and return the path of its header.

       `source` is recorded in the header to describe the database the
       cache was made from. Every entry of the database is read. The header
       is written last, so a cache whose header is missing is incomplete.

       Raises ValueError if the database holds extra metadata that cannot
       be stored, as described for encode_extra().'''
    directory.mkdir(parents=True)
    entries = tuple(database)

    for number, start in enumerate(range(0, len(entries), CHUNK_SIZE)):
        data = _dump([encode_entry(entry) for entry in entries[start:start + CHUNK_SIZE]])
        (directory / chunk_name(number)).write_bytes(zstd.compress(data, level=COMPRESSION_LEVEL))

    index = _DatabaseIndex.build(entries)
    (directory / INDEX).write_bytes(zstd.compress(_dump(encode_index(index)), level=COMPRESSION_LEVEL))

    header = directory / HEADER
    header.write_bytes(_dump({
        'format': FORMAT,
        'metadata': encode_metadata(database.metadata),
        'fallback_name': database._fallback_name,
        'entries': len(entries),
        'chunk_size': CHUNK_SIZE,
        'source': None if source is None else dict(source),
    }))

    return header


def chunk_count(entries: int, chunk_size: int) -> int:
    '''Return the number of chunk files holding a number of entries.'''
    return -(-entries // chunk_size)


class DATCache(
    FileDatabase,
    name='frit DAT cache',
    id=FORMAT,
    file_extensions=frozenset({'.json'}),
):
    '''A frit DAT cache, loaded from its header.

       Only the header is read when the cache is loaded. Chunk files are
       read from the directory of the header the first time an entry in
       them is needed, and at most `mem_entries` chunks are kept in memory
       at once, discarding the least recently used first. A `mem_entries`
       of None keeps every chunk that has been read.

       Matching reads the match index each time, and then only the chunks
       holding entries that the index shows may match. Chunks already in memory are checked before any other chunk
       file is read.

       Caches are only read from the filesystem, not from archives.'''
    __slots__ = (
        '__chunk_size',
        '__chunks',
        '__count',
        '__fallback',
        '__source',
        '__weakref__',
    )

    def __init__(self: Self, path: Path, /, *, mem_entries: int | None = DEFAULT_MEM_ENTRIES, **kwargs: Any) -> None:
        self.__chunks: LRUCache[int, tuple[DatabaseEntry, ...]] = LRUCache(mem_entries)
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

    @property
    def chunk_files(self: Self) -> tuple[Path, ...]:
        '''The paths of the chunk files of the cache, in order.'''
        return tuple(self.path.parent / chunk_name(n) for n in range(chunk_count(len(self), self.chunk_size)))

    def __read(self: Self, name: str) -> object:
        try:
            return json.loads(zstd.decompress((self.path.parent / name).read_bytes()))
        except (zstd.ZstdError, ValueError) as exc:
            raise InvalidFormat(f'{self.path.parent / name} is not a valid {FORMAT} file: {exc}') from exc

    def __load_chunk(self: Self, number: int) -> tuple[DatabaseEntry, ...]:
        data = self.__read(chunk_name(number))
        expected = min(self.chunk_size, len(self) - number * self.chunk_size)

        if not isinstance(data, list) or len(data) != expected:
            raise InvalidFormat(f'Chunk {number} of {self.path.parent} does not match its header')

        try:
            return tuple(decode_entry(entry) for entry in data)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise InvalidFormat(f'Chunk {number} of {self.path.parent} is not valid: {exc}') from exc

    def __chunk(self: Self, number: int) -> tuple[DatabaseEntry, ...]:
        return self.__chunks.get(number, lambda: self.__load_chunk(number))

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
        for number in range(chunk_count(len(self), self.chunk_size)):
            yield from self.__chunk(number)

    def entries_named(self: Self, name: str) -> tuple[DatabaseEntry, ...]:
        return tuple(entry for entry in self if entry.name == name)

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

    @property
    def _index(self: Self) -> _DatabaseIndex:
        '''The match index of the cache, read from its file each time it is needed.

           The index is not kept, since the indexes of large databases take
           much more memory than the entries kept in memory, and a database
           is usually matched against once.'''
        data = self.__read(INDEX)

        try:
            if not isinstance(data, dict):
                raise TypeError('the index must be an object')

            return decode_index(data)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise InvalidFormat(f'The match index of {self.path.parent} is not valid: {exc}') from exc

    def match_subject(self: Self, subject: MatchSubject, /, *, minimum: MatchKind = MatchKind.IDENTIFIER) -> tuple[DatabaseMatch, ...]:
        '''Match a ROM as described for frit.dat.base.ROMDatabase.match_subject(), reading only the chunks that may match.

           The entries that the match index shows may match are taken from
           the chunks already in memory first, and the remaining chunks are
           then read one at a time.'''
        index = self._index
        candidates = index.candidates(subject, minimum)
        by_chunk: dict[int, list[int]] = {}

        for e in candidates:
            by_chunk.setdefault(e // self.chunk_size, []).append(e)

        order = sorted(by_chunk, key=lambda n: (n not in self.__chunks, n))
        found: dict[int, DatabaseEntry] = {}

        for number in order:
            chunk = self.__chunk(number)
            found.update((e, chunk[e % self.chunk_size]) for e in by_chunk[number])

        return self._match_entries(subject, minimum, index, found.__getitem__)

    @property
    def info(self: Self) -> InfoDict:
        return {
            **super().info,
            'source': None if self.source is None else info_mapping(self.source),
        }


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    DATCache,
)

__all__: Final = (
    'CHUNK_SIZE',
    'DEFAULT_MEM_ENTRIES',
    'FORMAT',
    'HEADER',
    'INDEX',
    'DATCache',
    'chunk_count',
    'chunk_name',
    'decode_entry',
    'decode_extra',
    'decode_index',
    'decode_item',
    'decode_metadata',
    'encode_entry',
    'encode_extra',
    'encode_index',
    'encode_item',
    'encode_metadata',
    'write_cache',
)
