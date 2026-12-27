# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''FDAT files, FRIT's JSON DAT format.

   An FDAT file is one JSON object, encoded in UTF-8 with an optional
   byte-order mark. Its first key is `$fdat`, the version of the format
   as a `major.minor` string, followed by an optional `header` object and
   an optional `entries` array. Entries have a `name`, a `description`
   that defaults to the name, a `parent`, a `category`, `serials`, a
   `comment`, namespaced `meta` data, and an `items` array of files. Files
   have a `name`, a `kind` (`rom` by default), a `size`, a dump `status`
   (`good` by default), a `serial`, `hashes` keyed by FRIT's hash names, a
   `comment`, and `meta` data. The format is defined by the FDAT 1.0
   specification in `doc/specs/fdat/v1.0.md`.

   Every value is checked while it is read, and any value of the wrong
   type is reported with where it was found. Unknown keys are ignored,
   as are unknown hash names and, in files from a newer minor version of
   the format, unknown kinds and statuses, which are read as the
   defaults. Each of these is logged as a warning once per load.

   `comment` values of entries and files are kept as `comment` in their
   `extra` data. Keys of the reserved `meta` namespaces listed by the
   specification are kept in the `extra` data under the names FRIT uses
   for them, and private `x-` namespaces are kept as `meta:x-...`. A
   value kept this way MUST NOT have more than 64 levels of nested arrays
   and objects, counting a private namespace's own object, and is
   dropped with its loss recorded when written if it has.

   When written, values are written in a fixed order, and values equal to
   their defaults are left out. Data that FDAT cannot hold, including
   `identifiers`, `support`, hashes outside the registry, and `extra`
   data outside the namespace tables, is dropped, and values that FDAT
   can only hold in a changed form are converted, with each loss
   recorded. The `indent` flag selects between the indented form, with
   one space for each level, and the terse form, with no whitespace
   outside strings.'''

import codecs
import json
import logging
import re

from typing import TYPE_CHECKING, cast

from frit.core.dat.base import FileDatabase
from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind
from frit.core.dat.write import WritableDatabase
from frit.core.file.node import CreateFlag
from frit.core.types.exceptions import FRITException
from frit.core.types.format import PRIORITY_DEFAULT
lazy from frit.core.dat.write import DATConversionError, LossKind, fallback_text, scalar_text
lazy from frit.core.types.format import InvalidFormat
lazy from frit.core.util import write_all

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from typing import Final, Self

    from frit.core.dat.write import LossRecorder
    from frit.core.file.node import CreateFlagValue
    from frit.core.types.file import ROBinary, WRBinary
    from frit.core.types.info import InfoProp

_LOGGER: Final = logging.getLogger(__name__)

#: The version of the format written, and the newest version whose values are all known.
FDAT_VERSION: Final = (1, 0)

#: The hash names of the registry, in registry order, with the number of hexadecimal digits of each.
HASH_REGISTRY: Final[frozendict[str, int]] = frozendict({
    'crc32': 8,
    'md5': 32,
    'sha1': 40,
    'sha256': 64,
    'sha512': 128,
    'sha3_224': 56,
    'sha3_256': 64,
    'sha3_384': 96,
    'sha3_512': 128,
    'blake2b': 128,
    'blake2b_256': 64,
    'blake2s': 64,
    'blake3': 64,
    'xxh3_64': 16,
    'xxh3_128': 32,
})

#: The largest number of bytes read to find the end of the header.
HEADER_CAP: Final = 16 * 1024 * 1024

#: The number of bytes read at a time to find the end of the header.
HEADER_CHUNK: Final = 64 * 1024

_MAX_SIZE: Final = 2 ** 53 - 1
_PROBE: Final = re.compile(rb'\A(?:\xef\xbb\xbf)?\s*\{\s*"\$fdat"\s*:')
_HEADER_START: Final = re.compile(r'\A\s*\{\s*"\$fdat"\s*:\s*("[^"\\]*")\s*,\s*"header"\s*:\s*')
_VERSION: Final = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
_HASHES: Final = frozendict({name: re.compile(f'[0-9a-fA-F]{{{length}}}') for name, length in HASH_REGISTRY.items()})
_HEX: Final = re.compile('[0-9a-fA-F]+')
_SURROGATE: Final = re.compile('[\ud800-\udfff]')
_KINDS: Final = frozendict({kind.value: kind for kind in ItemKind})
_STATUSES: Final = frozendict({status.value: status for status in DumpStatus})
_EMPTY: Final[frozendict[str, InfoProp]] = frozendict()
_HEADER_FIELDS: Final = ('name', 'description', 'version', 'date', 'author', 'homepage', 'url', 'comment', 'category')
_X_PREFIX: Final = 'x-'
_META_PREFIX: Final = 'meta:'
#: The most levels of nested arrays and objects in a value kept from `meta`, so that whether a value is kept does not depend on the
#: stack space the JSON parser has, which differs between platforms.
_MAX_DEPTH: Final = 64

# The keys of the reserved namespaces, from section 6 of the specification, as (namespace, level, key, type) rows. The `extra` key of
# every row is the same as its key. Each pair of level and key appears in at most one row.
_TEXT: Final = 'text'
_INTEGER: Final = 'integer'
_ANY: Final = 'any'
_NAMESPACE_ROWS: Final = (
    *(('frit', 'header', key, _TEXT) for key in ('rootdir', 'type', 'header', 'forcemerging', 'forcenodump', 'forcepacking')),
    *(('frit', 'entry', key, _TEXT) for key in (
        'type', 'year', 'region', 'system', 'publisher', 'board', 'manufacturer', 'sourcefile', 'isbios', 'isdevice', 'ismechanical',
        'runnable', 'romof', 'sampleof',
    )),
    *(('frit', 'entry', key, _ANY) for key in (
        'release', 'biosset', 'media', 'archive', 'device_ref', 'chip', 'display', 'video', 'sound', 'input', 'dipswitch', 'configuration',
        'port', 'adjuster', 'driver', 'feature', 'device', 'slot', 'softwarelist', 'ramoption',
    )),
    *(('frit', 'item', key, _TEXT) for key in ('merge', 'bios', 'region', 'offset', 'optional', 'date')),
    *(('logiqx', 'header', key, _TEXT) for key in ('id', 'email', 'subset', 'piracy', 'tos')),
    *(('logiqx', 'header', key, _ANY) for key in ('clrmamepro', 'romcenter', 'romvault')),
    *(('logiqx', 'entry', key, _TEXT) for key in ('rebuildto', 'cloneofid', 'version')),
    *(('logiqx', 'entry', key, _ANY) for key in ('serial', 'link', 'trurip')),
    ('logiqx', 'item', 'mia', _TEXT),
    ('clrmamepro', 'header', 'forcezipping', _TEXT),
    ('clrmamepro', 'entry', 'driverstatus', _TEXT),
    *(('mame', 'header', key, _TEXT) for key in ('debug', 'mameconfig')),
    *(('mame', 'item', key, _TEXT) for key in ('index', 'writable')),
    ('libretro', 'header', 'count', _INTEGER),
    *(('libretro', 'entry', key, _TEXT) for key in (
        'name', 'rom_name', 'developer', 'franchise', 'genre', 'language', 'origin', 'tags', 'controls', 'enhancement_hw', 'esrb_rating',
        'pegi_rating', 'cero_rating', 'elspa_rating', 'set_fp1', 'set_fpm1',
    )),
    *(('libretro', 'entry', key, _INTEGER) for key in (
        'releaseyear', 'releasemonth', 'releaseday', 'users', 'analog', 'rumble', 'famitsu_rating', 'edge_rating', 'edge_issue',
    )),
    *(('bizhawk', 'entry', key, _TEXT) for key in ('status', 'notes', 'metadata', 'core')),
    ('openmsx', 'header', 'timestamp', _TEXT),
    *(('openmsx', 'entry', key, _TEXT) for key in ('company', 'country')),
    ('openmsx', 'item', 'original', _ANY),
    *(('openmsx', 'item', key, _TEXT) for key in ('media_type', 'type', 'start', 'remark', 'status')),
    *(('ares', 'header', key, _TEXT) for key in ('romset', 'drivers')),
    *(('ares', 'entry', key, _TEXT) for key in ('label', 'revision')),
)
#: For each level, the reserved namespaces, each mapping its keys to their types.
_READ_TABLES: Final = frozendict({
    level: frozendict({
        namespace: frozendict({key: kind for ns, lv, key, kind in _NAMESPACE_ROWS if ns == namespace and lv == level})
        for namespace in ('frit', 'logiqx', 'clrmamepro', 'mame', 'libretro', 'bizhawk', 'openmsx', 'ares')
    })
    for level in ('header', 'entry', 'item')
})
#: For each level, the `extra` keys written to a reserved namespace, each with its namespace and type.
_WRITE_TABLES: Final = frozendict({
    level: frozendict({key: (ns, kind) for ns, lv, key, kind in _NAMESPACE_ROWS if lv == level})
    for level in ('header', 'entry', 'item')
})


class _BadValue(FRITException):
    '''A value of an FDAT file that is not valid, with a description of what is wrong with it.'''


class _LoadState:
    '''The version of a file being read, and the unknown values to warn about after it is read.'''
    __slots__ = ('hashes', 'kinds', 'newer', 'statuses')

    def __init__(self: Self, minor: int) -> None:
        self.newer = minor > FDAT_VERSION[1]
        self.hashes: set[str] = set()
        self.kinds: set[str] = set()
        self.statuses: set[str] = set()

    def warn(self: Self, path: object) -> None:
        for name in sorted(self.hashes):
            _LOGGER.warning('%s: ignoring unknown hash name %r', path, name)
        for value in sorted(self.kinds):
            _LOGGER.warning('%s: reading unknown file kind %r as rom', path, value)
        for value in sorted(self.statuses):
            _LOGGER.warning('%s: reading unknown dump status %r as good', path, value)


def _version(value: object) -> int:
    '''Check the version of a file, returning its minor version.'''
    if type(value) is not str or (match := _VERSION.fullmatch(value)) is None:
        raise InvalidFormat(f'$fdat: invalid version {value!r}')

    if int(match[1]) != FDAT_VERSION[0]:
        raise InvalidFormat(f'$fdat: unsupported major version in {value!r}')

    return int(match[2])


def _text(obj: dict[str, object], key: str) -> str | None:
    value = obj.get(key)

    if value is None or type(value) is str:
        return value

    raise _BadValue(f'{key} must be a string')


def _freeze(value: object, depth: int = _MAX_DEPTH) -> InfoProp:
    '''Convert a JSON value to one that can be held in `extra` data: objects to frozendicts, and arrays to tuples.

       Raises _BadValue if the value has more than `depth` levels of nested arrays and objects.'''
    if type(value) is dict:
        if not depth:
            raise _BadValue(f'nested more than {_MAX_DEPTH} levels deep')

        return frozendict({k: _freeze(v, depth - 1) for k, v in cast('dict[str, object]', value).items()})

    if type(value) is list:
        if not depth:
            raise _BadValue(f'nested more than {_MAX_DEPTH} levels deep')

        return tuple(_freeze(v, depth - 1) for v in cast('list[object]', value))

    return cast('InfoProp', value)


def _too_deep(value: object, depth: int = _MAX_DEPTH) -> bool:
    '''Return whether a value to be written has more than `depth` levels of nested containers, which readers would reject.'''
    if isinstance(value, (frozendict, dict)):
        children: Iterable[object] = cast('Mapping[object, object]', value).values()
    elif isinstance(value, (tuple, list, set, frozenset)):
        children = cast('Iterable[object]', value)
    else:
        return False

    return not depth or any(_too_deep(child, depth - 1) for child in children)


def _object(value: object, key: str) -> dict[str, object] | None:
    if value is None or type(value) is dict:
        return cast('dict[str, object] | None', value)

    raise _BadValue(f'{key} must be an object')


def _meta(value: object, level: str, extra: dict[str, InfoProp]) -> None:
    '''Read the `meta` data of an object into its `extra` data.'''
    meta = _object(value, 'meta')

    if not meta:
        return

    tables = _READ_TABLES[level]

    for namespace, data in meta.items():
        space = _object(data, f'meta.{namespace}')

        if space is None:
            continue

        table = tables.get(namespace)

        if table is not None:
            for key, item in space.items():
                kind = table.get(key)

                if kind is None or item is None:
                    continue

                if (kind == _TEXT and type(item) is not str) or (kind == _INTEGER and type(item) is not int):
                    raise _BadValue(f'meta.{namespace}.{key} must be {"a string" if kind == _TEXT else "an integer"}')

                try:
                    extra[key] = _freeze(item)
                except _BadValue as e:
                    raise _BadValue(f'meta.{namespace}.{key}: {e}') from None
        elif namespace.startswith(_X_PREFIX):
            try:
                extra[_META_PREFIX + namespace] = _freeze(space)
            except _BadValue as e:
                raise _BadValue(f'meta.{namespace}: {e}') from None


def _hashes(value: object, state: _LoadState) -> frozendict[str, str]:
    hashes = _object(value, 'hashes')

    if not hashes:
        return cast('frozendict[str, str]', _EMPTY)

    ret = {}

    for name, digest in hashes.items():
        pattern = _HASHES.get(name)

        if pattern is None:
            state.hashes.add(name)
        elif digest is not None:
            if type(digest) is not str or pattern.fullmatch(digest) is None:
                raise _BadValue(f'hashes.{name} must be {HASH_REGISTRY[name]} hexadecimal digits')

            ret[name] = digest.lower()

    return frozendict(ret)


def _item(obj: object, state: _LoadState) -> EntryItem:
    if type(obj) is not dict:
        raise _BadValue('must be an object')

    item = cast('dict[str, object]', obj)
    name = item.get('name')

    if type(name) is not str:
        raise _BadValue('name must be a string')

    value = item.get('kind')
    kind = ItemKind.ROM if value is None else _KINDS.get(value) if type(value) is str else None

    if kind is None:
        if type(value) is not str or not state.newer:
            raise _BadValue(f'unknown kind {value!r}')

        state.kinds.add(value)
        kind = ItemKind.ROM

    value = item.get('status')
    status = DumpStatus.GOOD if value is None else _STATUSES.get(value) if type(value) is str else None

    if status is None:
        if type(value) is not str or not state.newer:
            raise _BadValue(f'unknown status {value!r}')

        state.statuses.add(value)
        status = DumpStatus.GOOD

    size = item.get('size')

    if size is not None and (type(size) is not int or not 0 <= size <= _MAX_SIZE):
        raise _BadValue(f'size must be an integer from 0 to {_MAX_SIZE}')

    comment = _text(item, 'comment')
    meta = item.get('meta')
    extra: frozendict[str, InfoProp] = _EMPTY

    if comment is not None or meta is not None:
        values: dict[str, InfoProp] = {}

        if comment is not None:
            values['comment'] = comment

        _meta(meta, 'item', values)
        extra = frozendict(values) if values else _EMPTY

    return EntryItem(
        name=name,
        size=size,
        hashes=_hashes(item.get('hashes'), state),
        kind=kind,
        dump_status=status,
        serial=_text(item, 'serial'),
        extra=extra,
    )


def _entry(obj: object, state: _LoadState) -> DatabaseEntry:
    if type(obj) is not dict:
        raise _BadValue('must be an object')

    entry = cast('dict[str, object]', obj)
    name = entry.get('name')

    if type(name) is not str:
        raise _BadValue('name must be a string')

    items = entry.get('items')

    if items is None:
        built: tuple[EntryItem, ...] = ()
    elif type(items) is list:
        built_items = []

        for index, item in enumerate(cast('list[object]', items)):
            try:
                built_items.append(_item(item, state))
            except _BadValue as e:
                raise _BadValue(f'items[{index}]: {e}') from None

        built = tuple(built_items)
    else:
        raise _BadValue('items must be an array')

    serials = entry.get('serials')

    if serials is None:
        serial_set: frozenset[str] = frozenset()
    elif type(serials) is list and all(type(serial) is str for serial in cast('list[object]', serials)):
        serial_set = frozenset(cast('list[str]', serials))
    else:
        raise _BadValue('serials must be an array of strings')

    description = _text(entry, 'description')
    comment = _text(entry, 'comment')
    meta = entry.get('meta')
    extra: frozendict[str, InfoProp] = _EMPTY

    if comment is not None or meta is not None:
        values: dict[str, InfoProp] = {}

        if comment is not None:
            values['comment'] = comment

        _meta(meta, 'entry', values)
        extra = frozendict(values) if values else _EMPTY

    return DatabaseEntry(
        name=name,
        description=name if description is None else description,
        items=built,
        parent=_text(entry, 'parent'),
        category=_text(entry, 'category'),
        serials=serial_set,
        extra=extra,
    )


def _header(obj: object) -> DatabaseMetadata:
    header = _object(obj, 'header')

    if header is None:
        return DatabaseMetadata()

    extra: dict[str, InfoProp] = {}
    _meta(header.get('meta'), 'header', extra)
    fields = {key: _text(header, key) for key in _HEADER_FIELDS}

    return DatabaseMetadata(**fields, extra=frozendict(extra))


def _no_constant(name: str) -> object:
    raise ValueError(f'{name} is not valid JSON')


def _finite(text: str) -> float:
    '''Parse a JSON number with a fraction or exponent, rejecting one too large for a float rather than reading it as infinity.'''
    value = float(text)

    if value in (float('inf'), float('-inf')):
        raise ValueError(f'the number {text[:32]} is too large')

    return value


def _encode(text: str) -> bytes:
    '''Encode JSON text as UTF-8, escaping any lone surrogate, which UTF-8 cannot hold, as a JSON `\\u` escape.'''
    try:
        return text.encode('utf-8')
    except UnicodeEncodeError:
        # Surrogates only occur inside strings of the JSON text, where the escape reads back as the same character.
        return _SURROGATE.sub(lambda match: f'\\u{ord(match[0]):04x}', text).encode('utf-8')


def _parse(data: bytes) -> dict[str, object]:
    '''Parse a whole file as JSON.

       The probe has already checked that the file starts with an object,
       so a file that parses is an object.'''
    try:
        return cast('dict[str, object]', json.loads(data.decode('utf-8-sig'), parse_constant=_no_constant, parse_float=_finite))
    except (ValueError, RecursionError) as e:
        raise InvalidFormat(f'Invalid JSON: {e}') from None


def _header_end(text: str, start: int) -> int | None:
    '''Return the index just past the JSON value starting at `start` in `text`, or None if it does not end in `text`.

       The value is scanned for its end without being parsed: strings,
       escapes, and the nesting of objects and arrays are tracked, so that
       only the end of the outermost value is found.'''
    depth = 0
    index = start
    length = len(text)

    while index < length:
        char = text[index]

        if char == '"':
            index += 1

            while True:
                quote = text.find('"', index)

                if quote < 0:
                    return None

                backslashes = 0

                while quote - 1 - backslashes >= start and text[quote - 1 - backslashes] == '\\':
                    backslashes += 1

                index = quote + 1

                if backslashes % 2 == 0:
                    break

            if depth == 0:
                return index

            continue

        if char in '{[':
            depth += 1
        elif char in '}]':
            depth -= 1

            if depth == 0:
                return index + 1
        elif depth == 0 and not char.isspace():
            # A value that is not an object, array, or string, such as null, ends at the next delimiter.
            end = index

            while end < length and text[end] not in ',}] \t\r\n':
                end += 1

            return end if end < length else None

        index += 1

    return None


class FDATFile(
    FileDatabase, WritableDatabase,
    name='FRIT FDAT',
    id='fdat',
    file_extensions=frozenset({'.fdat', '.json'}),
    preferred_extension='.fdat',
    priority=PRIORITY_DEFAULT,
    write_flags=frozendict({
        'indent': CreateFlag(
            type=bool,
            default=True,
            doc='Write the indented form, with one space for each level, rather than the terse form with no whitespace outside strings.',
        ),
    }),
):
    '''An FDAT file, as described for the module.

       The header is read from the start of the file when it follows
       `$fdat`, as written, reading no more than HEADER_CAP bytes, and from
       the whole file otherwise. The header and entries are checked as
       they are read, as described for the module.

       When frit.native.dat is installed, the entries are read with it.
       It reads only files that this module reads without error, to the
       same entries with the same warnings, and this module reads any
       other file, so that errors are reported the same way either way.

       Files are written with `$fdat` first and `header` second, as UTF-8
       without a byte-order mark, with LF line endings, leaving out an
       empty header and an empty entries array. Hashes are written
       in registry order, lower-cased and with leading zeros, and serial
       numbers in sorted order. Entries are written when one of their
       files has a size or a valid hash from the registry, rather than one
       of the frit.core.dat.types.FILE_HASHES only.'''
    __slots__ = ()

    @classmethod
    def _probe(cls: type[FDATFile], head: bytes) -> bool:
        return _PROBE.match(head) is not None

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        decoder = codecs.getincrementaldecoder('utf-8-sig')(errors='strict')
        text = ''
        read = 0
        match = None
        start = 0

        try:
            while read < HEADER_CAP:
                chunk = file.read(min(HEADER_CHUNK, HEADER_CAP - read))
                read += len(chunk)
                text += decoder.decode(chunk, final=not chunk)

                if match is None:
                    # The start is decided by the first chunk, unless the version alone is longer than a chunk.
                    match = _HEADER_START.match(text)

                    if match is None:
                        break

                    start = match.end()

                end = _header_end(text, start)

                if end is not None:
                    _version(json.loads(match[1]))
                    return self.__checked_header(json.JSONDecoder(parse_constant=_no_constant, parse_float=_finite).raw_decode(text[start:end])[0])

                if not chunk:
                    break
        except (ValueError, RecursionError) as e:
            raise InvalidFormat(f'{self.path}: invalid JSON in the header: {e}') from None

        if match is not None and read >= HEADER_CAP:
            raise InvalidFormat(f'{self.path}: the header does not end within {HEADER_CAP} bytes')

        file.seek(0)
        document = _parse(file.read())
        _version(document.get('$fdat'))
        return self.__checked_header(document.get('header'))

    def __checked_header(self: Self, value: object) -> DatabaseMetadata:
        try:
            return _header(value)
        except _BadValue as e:
            raise InvalidFormat(f'{self.path}: header: {e}') from None

    def __native_entries(self: Self, data: bytes) -> tuple[DatabaseEntry, ...] | None:
        '''Read the entries with frit.native.dat, returning None when it is not installed or the file needs this reader.'''
        try:
            from frit.native.dat import DatFDATError, parse_fdat
        except ImportError:
            return None

        try:
            entries, hashes, kinds, statuses = parse_fdat(
                data, FDAT_VERSION, HASH_REGISTRY, _READ_TABLES, _KINDS, _STATUSES, DatabaseEntry, EntryItem,
            )
        except DatFDATError:
            return None

        # The minor version only decides how values are read, which the native parser has already done.
        state = _LoadState(FDAT_VERSION[1])
        state.hashes.update(hashes)
        state.kinds.update(kinds)
        state.statuses.update(statuses)
        state.warn(self.path)
        return entries

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        data = file.read()
        native = self.__native_entries(data)

        if native is not None:
            return native

        document = _parse(data)

        # The version was checked when the metadata was read; it is read again for its minor version.
        state = _LoadState(_version(document.get('$fdat')))

        entries = document.get('entries')

        if entries is None:
            entries = []
        elif type(entries) is not list:
            raise InvalidFormat(f'{self.path}: entries must be an array')

        built = []

        for index, entry in enumerate(cast('list[object]', entries)):
            try:
                built.append(_entry(entry, state))
            except _BadValue as e:
                raise InvalidFormat(f'{self.path}: entries[{index}]: {e}') from None
            except Exception as e:
                raise InvalidFormat(f'{self.path}: entries[{index}]: {e}') from None

        state.warn(self.path)
        return tuple(built)

    @classmethod
    def _writable_entry(cls: type[FDATFile], entry: DatabaseEntry, /) -> bool:
        return any(
            (type(item.size) is int and 0 <= item.size <= _MAX_SIZE)
            or any(name in HASH_REGISTRY and _written_hash(name, value)[0] is not None for name, value in item.hashes.items())
            for item in entry.items
        )

    @classmethod
    def _write(
        cls: type[FDATFile],
        metadata: DatabaseMetadata,
        entries: Sequence[DatabaseEntry],
        target: WRBinary,
        flags: frozendict[str, CreateFlagValue],
        recorder: LossRecorder,
        /,
    ) -> None:
        writer = _Writer(recorder)
        document: dict[str, object] = {'$fdat': f'{FDAT_VERSION[0]}.{FDAT_VERSION[1]}'}
        header = writer.header(metadata)

        if header:
            document['header'] = header
            # The header is read back from no more than HEADER_CAP bytes at the start of the file, so a larger one could not be read.
            size = len(_encode(cls.__dumps(document, flags)))

            if size > HEADER_CAP:
                raise DATConversionError(f'The FDAT header would take {size} bytes, more than the {HEADER_CAP} that can be read back')

        written = [writer.entry(entry) for entry in entries]

        if written:
            document['entries'] = written

        write_all(target, _encode(cls.__dumps(document, flags) + '\n'))

    @staticmethod
    def __dumps(document: dict[str, object], flags: frozendict[str, CreateFlagValue]) -> str:
        if flags['indent']:
            return json.dumps(document, ensure_ascii=False, allow_nan=False, indent=1)

        return json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _written_hash(name: str, value: object) -> tuple[str | None, bool]:
    '''Return the value written for a hash in the registry, or None if it cannot be written, with whether it was changed.'''
    if type(value) is not str:
        return None, False

    written = value.lower()

    if _HEX.fullmatch(written) is not None and len(written) < HASH_REGISTRY[name]:
        written = written.zfill(HASH_REGISTRY[name])

    if _HASHES[name].fullmatch(written) is None:
        return None, False

    return written, written != value


class _Writer:
    '''Converts the data of a database to JSON values, recording what is lost or changed.'''
    __slots__ = ('entry_name', 'item_name', 'recorder')

    def __init__(self: Self, recorder: LossRecorder) -> None:
        self.recorder = recorder
        self.entry_name: str | None = None
        self.item_name: str | None = None

    def lose(self: Self, kind: LossKind, field: str, detail: str) -> None:
        self.recorder.record(kind, field, detail, entry=self.entry_name, item=self.item_name)

    def text(self: Self, value: InfoProp, field: str) -> str | None:
        '''Convert a value to text, recording the change, or return None if it is None.'''
        if value is None or type(value) is str:
            return value

        if isinstance(value, tuple) and all(type(part) is str for part in value):
            self.lose(LossKind.CHANGED_VALUE, field, 'Several values were joined with newlines')
            return '\n'.join(cast('tuple[str, ...]', value))

        text = scalar_text(value)

        if text is not None:
            self.lose(LossKind.CHANGED_VALUE, field, f'A {type(value).__name__} value was written as text')
            return text

        text, detail = fallback_text(value)
        self.lose(LossKind.CHANGED_VALUE, field, detail)
        return text

    def json(self: Self, value: InfoProp, field: str) -> object:
        '''Convert a value to a JSON value FDAT readers accept, recording what is changed or lost.'''
        if value is None or type(value) in (str, bool, int):
            return value

        if type(value) is float:
            if value != value or value in (float('inf'), float('-inf')):
                self.lose(LossKind.CHANGED_VALUE, field, 'A number JSON cannot hold was written as text')
                return str(value)

            return value

        if isinstance(value, (tuple, list)):
            return [self.json(part, f'{field}[{index}]') for index, part in enumerate(value)]

        if isinstance(value, (set, frozenset)):
            self.lose(LossKind.CHANGED_VALUE, field, 'A set was written as a sorted array')
            parts = [self.json(part, field) for part in value]
            return sorted(parts, key=lambda part: json.dumps(part, ensure_ascii=False, sort_keys=True))

        if isinstance(value, (frozendict, dict)):
            return self.mapping(cast('Mapping[object, InfoProp]', value), field)

        return self.text(value, field)

    def mapping(self: Self, value: Mapping[object, InfoProp], field: str) -> dict[str, object]:
        ret: dict[str, object] = {}
        converted = []

        for key, part in value.items():
            if type(key) is str:
                ret[key] = self.json(part, f'{field}.{key}')
            else:
                converted.append((key, part))

        for key, part in converted:
            name = scalar_text(cast('InfoProp', key))

            if name is None:
                name = fallback_text(cast('InfoProp', key))[0]

            if name in ret:
                self.lose(LossKind.DROPPED_FIELD, f'{field}.{name}', 'A key written as text would repeat another key')
            else:
                self.lose(LossKind.CHANGED_VALUE, f'{field}.{name}', f'A {type(key).__name__} key was written as text')
                ret[name] = self.json(part, f'{field}.{name}')

        return ret

    def meta(self: Self, extra: Mapping[str, InfoProp], level: str, prefix: str, comment: bool) -> tuple[dict[str, object], str | None]:
        '''Convert `extra` data to a `meta` object, returning it with the comment, if `comment` is True.'''
        table = _WRITE_TABLES[level]
        meta: dict[str, dict[str, object]] = {}
        text = None

        for key, value in extra.items():
            field = f'{prefix}extra.{key}'

            if key == 'comment' and comment:
                text = self.text(value, field)
            elif (row := table.get(key)) is not None:
                namespace, kind = row

                if kind == _TEXT:
                    written: object = self.text(value, field)
                elif kind == _INTEGER:
                    if type(value) is not int:
                        self.lose(LossKind.DROPPED_FIELD, field, 'The value is not an integer')
                        continue

                    written = value
                elif _too_deep(value):
                    self.lose(LossKind.DROPPED_FIELD, field, f'The value is nested more than {_MAX_DEPTH} levels deep')
                    continue
                else:
                    written = self.json(value, field)

                if written is not None:
                    meta.setdefault(namespace, {})[key] = written
            elif key.startswith(_META_PREFIX + _X_PREFIX):
                if _too_deep(value):
                    self.lose(LossKind.DROPPED_FIELD, field, f'The value is nested more than {_MAX_DEPTH} levels deep')
                elif isinstance(value, (frozendict, dict)):
                    meta[key.removeprefix(_META_PREFIX)] = self.mapping(cast('Mapping[object, InfoProp]', value), field)
                else:
                    self.lose(LossKind.DROPPED_FIELD, field, 'A private namespace must be a mapping')
            else:
                self.lose(LossKind.DROPPED_FIELD, field, 'FDAT does not hold this value')

        return cast('dict[str, object]', meta), text

    def header(self: Self, metadata: DatabaseMetadata) -> dict[str, object]:
        self.entry_name = self.item_name = None
        ret: dict[str, object] = {key: value for key in _HEADER_FIELDS if (value := getattr(metadata, key)) is not None}
        # An `extra` comment is only written when the header has no comment of its own, and is dropped like other values otherwise.
        meta, comment = self.meta(metadata.extra, 'header', 'metadata.', metadata.comment is None)

        if comment is not None:
            ret['comment'] = comment
            ret = {key: ret[key] for key in _HEADER_FIELDS if key in ret}

        if meta:
            ret['meta'] = meta

        return ret

    def entry(self: Self, entry: DatabaseEntry) -> dict[str, object]:
        self.entry_name = entry.name
        self.item_name = None
        ret: dict[str, object] = {'name': entry.name}

        if entry.description is not None and entry.description != entry.name:
            ret['description'] = entry.description
        if entry.parent is not None:
            ret['parent'] = entry.parent
        if entry.category is not None:
            ret['category'] = entry.category
        if entry.serials:
            ret['serials'] = sorted(entry.serials)
        if entry.identifiers:
            self.lose(LossKind.DROPPED_FIELD, 'identifiers', 'FDAT does not hold identifiers')
        if entry.support is not None:
            self.lose(LossKind.DROPPED_FIELD, 'support', 'FDAT does not hold support statuses')

        meta, comment = self.meta(entry.extra, 'entry', '', True)

        if comment is not None:
            ret['comment'] = comment
        if meta:
            ret['meta'] = meta

        items = [self.item(item) for item in entry.items]
        self.item_name = None

        if items:
            ret['items'] = items

        return ret

    def item(self: Self, item: EntryItem) -> dict[str, object]:
        self.item_name = item.name
        ret: dict[str, object] = {'name': item.name}

        if item.kind is not ItemKind.ROM:
            ret['kind'] = item.kind.value
        if item.size is not None:
            if type(item.size) is int and 0 <= item.size <= _MAX_SIZE:
                ret['size'] = item.size
            else:
                self.lose(LossKind.DROPPED_FIELD, 'size', f'The size is not from 0 to {_MAX_SIZE}')
        if item.dump_status is not DumpStatus.GOOD:
            ret['status'] = item.dump_status.value
        if item.serial is not None:
            ret['serial'] = item.serial
        if item.support is not None:
            self.lose(LossKind.DROPPED_FIELD, 'support', 'FDAT does not hold support statuses')

        hashes = self.hashes(item.hashes)

        if hashes:
            ret['hashes'] = hashes

        meta, comment = self.meta(item.extra, 'item', '', True)

        if comment is not None:
            ret['comment'] = comment
        if meta:
            ret['meta'] = meta

        return ret

    def hashes(self: Self, hashes: Mapping[str, str]) -> dict[str, str]:
        for name in hashes:
            if name not in HASH_REGISTRY:
                self.lose(LossKind.DROPPED_FIELD, f'hashes.{name}', 'The hash is not in the FDAT hash registry')

        ret = {}

        for name in HASH_REGISTRY:
            value = hashes.get(name)

            if value is None:
                continue

            written, changed = _written_hash(name, value)

            if written is None:
                self.lose(LossKind.DROPPED_FIELD, f'hashes.{name}', f'The value is not {HASH_REGISTRY[name]} hexadecimal digits')
                continue

            if changed:
                self.lose(LossKind.CHANGED_VALUE, f'hashes.{name}', 'The value was written in lower case with leading zeros')

            ret[name] = written

        return ret


#: The formats provided by this module.
FORMATS: Final = (
    FDATFile,
)

__all__: Final = (
    'FDAT_VERSION',
    'HASH_REGISTRY',
    'HEADER_CAP',
    'HEADER_CHUNK',
    'FDATFile',
)
