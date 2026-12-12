# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ClrMamePro text DAT files.

   ClrMamePro DAT files consist of blocks of the form `key ( ... )` holding
   `key value` pairs and nested blocks. Values are separated by whitespace,
   and may be enclosed in double quotes to include whitespace. There is no
   escape syntax. A `clrmamepro` block holds the header, and `game`,
   `machine`, and `resource` blocks hold entries, with `rom` and `disk`
   blocks for their files and `sample` values for audio samples. Other
   top-level blocks are ignored, and other blocks nested in the header or
   in entries are kept as extra data. This is the format written by
   ClrMamePro and by MAME with `-listinfo`, and used by libretro-database.

   Files are written as UTF-8 text, with the values in the order SabreTools
   writes them. Values are quoted, apart from sizes and hashes, and as
   there is no escape syntax, double quotes in values are replaced with two
   single quotes, as SabreTools does.'''

import re

from typing import TYPE_CHECKING, cast

from frit.core.dat.base import FileDatabase
from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, normalize_hashes
from frit.core.dat.write import WritableDatabase
lazy from frit.core.dat.write import LossKind, fallback_text, scalar_text
lazy from frit.core.types.format import InvalidFormat
lazy from frit.core.util import write_all

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from typing import ClassVar, Final, Self

    from frit.core.dat.write import LossRecorder
    from frit.core.file.node import CreateFlagValue
    from frit.core.types.file import ROBinary, WRBinary
    from frit.core.types.info import InfoProp

type _Value = str | _Block
type _Block = list[tuple[str, _Value]]

_TOKEN: Final = re.compile(r'"([^"]*)"|([()])|([^\s()"]+)')
_ENTRY_BLOCKS: Final = frozenset({'game', 'machine', 'resource'})
_ITEM_BLOCKS: Final = frozenset({'rom', 'disk'})
_HEADER_BLOCK: Final = 'clrmamepro'
_HEADER_FIELDS: Final = ('name', 'description', 'version', 'date', 'author', 'homepage', 'url', 'comment', 'category')
_ENTRY_FIELDS: Final = frozenset({'name', 'description', 'cloneof', 'category', 'serial'})
_ITEM_FIELDS: Final = frozenset({'name', 'size', 'crc', 'md5', 'sha1', 'sha256', 'status', 'serial'})
_HASHES: Final = frozendict({'crc': 'crc32', 'md5': 'md5', 'sha1': 'sha1', 'sha256': 'sha256'})
_STATUSES: Final = frozendict({status.value: status for status in DumpStatus})


def _decode(data: bytes, *, partial: bool = False) -> str:
    '''Decode a DAT file as UTF-8, or as Latin-1 if it is not valid UTF-8.

       If `partial` is True, `data` may end partway through a UTF-8
       character, in which case that character is left out.'''
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError as exc:
        if partial and exc.start >= len(data) - 3 and exc.reason == 'unexpected end of data':
            return _decode(data[:exc.start])

        return data.decode('latin-1')


def _tokens(text: str) -> Iterator[tuple[str, bool]]:
    '''Yield the tokens of a DAT file, with whether each one was quoted.'''
    for match in _TOKEN.finditer(text):
        quoted, paren, bare = match.groups()

        if quoted is not None:
            yield quoted, True
        else:
            yield paren or bare, False


def _parse(tokens: Iterator[tuple[str, bool]], *, top: bool = False, first: bool = False) -> _Block:
    '''Parse tokens into a block of key and value pairs, up to the closing parenthesis of the block.

       If `top` is True, the end of the tokens ends the block instead. If
       `first` is also True, parsing ends after the first value or block.'''
    block: _Block = []

    for key, quoted in tokens:
        if key == ')' and not quoted:
            if top:
                raise InvalidFormat('Unbalanced closing parenthesis')

            return block

        if key == '(' and not quoted:
            raise InvalidFormat('Block without a key')

        try:
            value, value_quoted = next(tokens)
        except StopIteration:
            raise InvalidFormat(f'Missing value for {key}') from None

        if value == '(' and not value_quoted:
            block.append((key, _parse(tokens)))
        elif value == ')' and not value_quoted:
            raise InvalidFormat(f'Missing value for {key}')
        else:
            block.append((key, value))

        if first:
            return block

    if not top:
        raise InvalidFormat('Unterminated block')

    return block


def _combine[K: (str, str | int)](extra: dict[K, list[InfoProp]]) -> dict[K, InfoProp]:
    '''Keep single values as they are, and combine values of keys that appear more than once into a tuple.'''
    return {k: v[0] if len(v) == 1 else tuple(v) for k, v in extra.items()}


def _mapping(block: _Block) -> frozendict[str | int, InfoProp]:
    '''Convert a nested block to a mapping of its keys to their values, as described for _fields().'''
    extra: dict[str | int, list[InfoProp]] = {}

    for key, value in block:
        extra.setdefault(key, []).append(value if isinstance(value, str) else _mapping(value))

    return frozendict(_combine(extra))


def _fields(
    block: _Block, known: frozenset[str] | tuple[str, ...], skip: frozenset[str] = frozenset(),
) -> tuple[dict[str, str], dict[str, InfoProp]]:
    '''Split the values of a block into known fields and other fields.

       Values of keys that appear more than once are combined into a
       tuple among the other fields. Nested blocks are kept among the
       other fields as mappings of their keys to their values, combined
       in the same way, unless their key is in `skip`.'''
    fields: dict[str, str] = {}
    extra: dict[str, list[InfoProp]] = {}

    for key, value in block:
        if not isinstance(value, str):
            if key not in skip:
                extra.setdefault(key, []).append(_mapping(value))
        elif key in known and key not in fields:
            fields[key] = value
        else:
            extra.setdefault(key, []).append(value)

    return fields, _combine(extra)


def _item(block: _Block, kind: ItemKind) -> EntryItem:
    fields, extra = _fields(block, _ITEM_FIELDS)
    size = fields.get('size')

    if size is not None and not size.isdigit():
        raise InvalidFormat(f'Invalid size {size!r}')

    return EntryItem(
        name=fields.get('name', ''),
        size=None if size is None else int(size),
        hashes=normalize_hashes({_HASHES[k]: v for k, v in fields.items() if k in _HASHES}),
        kind=kind,
        dump_status=_STATUSES.get(fields.get('status', 'good').lower(), DumpStatus.GOOD),
        serial=fields.get('serial'),
        extra=frozendict(extra),
    )


def _entry(key: str, block: _Block) -> DatabaseEntry:
    fields, extra = _fields(block, _ENTRY_FIELDS, _ITEM_BLOCKS)
    items = []

    for item_key, value in block:
        if isinstance(value, list) and item_key in ('rom', 'disk'):
            items.append(_item(value, ItemKind(item_key)))
        elif isinstance(value, str) and item_key == 'sample':
            items.append(EntryItem(name=value, kind=ItemKind.SAMPLE))

    extra.pop('sample', None)

    if key != 'game':
        extra['type'] = key

    return DatabaseEntry(
        name=fields.get('name', ''),
        description=fields.get('description'),
        items=tuple(items),
        parent=fields.get('cloneof'),
        category=fields.get('category'),
        serials=frozenset(filter(None, (fields.get('serial'),))),
        extra=frozendict(extra),
    )


def _metadata(header: _Block) -> DatabaseMetadata:
    fields, extra = _fields(header, _HEADER_FIELDS)

    return DatabaseMetadata(
        name=fields.get('name'),
        description=fields.get('description'),
        version=fields.get('version'),
        date=fields.get('date'),
        author=fields.get('author'),
        homepage=fields.get('homepage'),
        url=fields.get('url'),
        comment=fields.get('comment'),
        category=fields.get('category'),
        extra=frozendict(extra),
    )


_BARE_KEY: Final = re.compile(r'\A[^\s()"]+\Z')
_WRITTEN_HASHES: Final = (('crc32', 'crc'), ('md5', 'md5'), ('sha1', 'sha1'), ('sha256', 'sha256'))
# Values of the header, in the order SabreTools writes them. Other header data is written after them.
_HEADER_ORDER: Final = (
    'name', 'description', 'rootdir', 'category', 'version', 'date', 'author', 'homepage', 'url', 'comment', 'header', 'type',
    'forcemerging', 'forcezipping', 'forcepacking', 'forcenodump',
)
# Values of entries written before their files, in the order SabreTools writes them. Other data not listed here or
# in _ENTRY_AFTER is written after these.
_ENTRY_BEFORE: Final = ('driverstatus', 'year', 'manufacturer', 'romof', 'sampleof', 'release', 'biosset')
# Blocks of entries written after their files, in the order SabreTools writes them.
_ENTRY_AFTER: Final = (
    'media', 'archive', 'chip', 'video', 'sound', 'input', 'dipswitch', 'driver', 'device_ref', 'display', 'configuration',
    'port', 'adjuster', 'feature', 'device', 'slot', 'softwarelist', 'ramoption',
)
# Types read from the block an entry was in. Entries read from `game` blocks have no type, so a type of `game` is data.
_ENTRY_TYPES: Final = frozenset({'machine', 'resource'})
_MULTIPLE: Final = (tuple, list)
_MAPPINGS: Final = (frozendict, dict)


class _BlockWriter:
    '''Formats the blocks of one ClrMamePro DAT file, recording what cannot be written.

       A writer belongs to a single write, and is not meant to be used from
       several threads at once.'''
    __slots__ = ('__entry', '__item', '__recorder')

    def __init__(self: Self, recorder: LossRecorder) -> None:
        self.__recorder = recorder
        self.__entry: str | None = None
        self.__item: str | None = None

    def at(self: Self, entry: str | None, item: str | None = None) -> None:
        '''Set the entry and file that later losses are recorded for.'''
        self.__entry = entry
        self.__item = item

    def lose(self: Self, kind: LossKind, field: str, detail: str) -> None:
        self.__recorder.record(kind, field, detail, entry=self.__entry, item=self.__item)

    def quote(self: Self, text: str, field: str) -> str:
        '''Return text as a quoted value, replacing double quotes with two single quotes as SabreTools does.'''
        if '"' in text:
            self.lose(LossKind.CHANGED_VALUE, field, 'Double quotes were replaced with two single quotes')
            text = text.replace('"', "''")

        return f'"{text}"'

    def scalar(self: Self, value: InfoProp, field: str) -> str:
        '''Return the text of a single value, writing other values as their string representation and recording the change.'''
        text = scalar_text(value)

        if text is None:
            text, detail = fallback_text(value)
            self.lose(LossKind.CHANGED_VALUE, field, detail)

        return text

    def pairs(self: Self, key: str, value: InfoProp, field: str) -> Iterator[str]:
        '''Yield the `key value` pairs and `key ( ... )` blocks holding a value.

           Tuples and lists are written as repeated keys, and mappings as
           nested blocks, with their values written in the same way.
           Missing values are left out.'''
        if value is None:
            return

        if not _BARE_KEY.match(key):
            self.lose(LossKind.DROPPED_FIELD, field, 'The name cannot be used as a key in a ClrMamePro DAT file')
            return

        match value:
            case tuple() | list():
                for part in value:
                    yield from self.pairs(key, part, field)
            case frozendict() | dict():
                mapping = cast('Mapping[str | int, InfoProp]', value)
                inner = ' '.join(part for k, v in mapping.items() for part in self.pairs(str(k), v, f'{field}.{k}'))
                yield f'{key} ( {inner} )' if inner else f'{key} ( )'
            case _:
                yield f'{key} {self.quote(self.scalar(value, field), field)}'

    def bare(self: Self, key: str, value: str | None) -> Iterator[str]:
        '''Yield a pair whose value is always a valid bare token, such as a size or a hash, without quotes.'''
        if value is not None:
            yield f'{key} {value}'


def _ordered(values: Mapping[str, InfoProp], order: Sequence[str]) -> Iterator[tuple[str, InfoProp]]:
    '''Yield the items of `values` named in `order`, in that order, followed by the others in their own order.'''
    yield from ((key, values[key]) for key in order if key in values)
    yield from ((key, value) for key, value in values.items() if key not in order)


def _header_lines(metadata: DatabaseMetadata, cmp: _BlockWriter) -> Iterator[str]:
    cmp.at(None)
    values: dict[str, InfoProp] = {
        key: value for key, value in (
            ('name', metadata.name), ('description', metadata.description), ('category', metadata.category),
            ('version', metadata.version), ('date', metadata.date), ('author', metadata.author), ('homepage', metadata.homepage),
            ('url', metadata.url), ('comment', metadata.comment),
        ) if value is not None
    }
    extra = dict(metadata.extra)
    options = extra.pop('clrmamepro', None)

    # The clrmamepro element of Logiqx XML DAT files holds the options that ClrMamePro DAT files have in their header.
    if isinstance(options, _MAPPINGS):
        for key, value in cast('Mapping[str | int, InfoProp]', options).items():
            if isinstance(value, _MULTIPLE + _MAPPINGS) or str(key) in values or str(key) in extra:
                cmp.lose(LossKind.DROPPED_FIELD, f'metadata.clrmamepro.{key}', 'The ClrMamePro header cannot hold this value')
            else:
                values[str(key)] = value
    elif options is not None:
        extra['clrmamepro'] = options

    lines = [f'\t{line}' for key, value in _ordered(values | extra, _HEADER_ORDER) for line in cmp.pairs(key, value, f'metadata.{key}')]

    if lines:
        yield 'clrmamepro ('
        yield from lines
        yield ')'
        yield ''


def _item_line(entry: str, item: EntryItem, cmp: _BlockWriter) -> str:
    cmp.at(entry, item.name)

    if item.support is not None:
        cmp.lose(LossKind.DROPPED_FIELD, 'support', 'ClrMamePro DAT files cannot hold support status')

    if item.kind is ItemKind.SAMPLE:
        for name, present in (
            ('size', item.size is not None), ('hashes', bool(item.hashes)), ('dump_status', item.dump_status is not DumpStatus.GOOD),
            ('serial', item.serial is not None), ('extra', bool(item.extra)),
        ):
            if present:
                cmp.lose(LossKind.DROPPED_FIELD, name, 'Samples only have a name in ClrMamePro DAT files')

        return f'\tsample {cmp.quote(item.name, "name")}'

    parts = [f'name {cmp.quote(item.name, "name")}']
    parts.extend(cmp.bare('size', None if item.size is None else str(item.size)))

    for name, key in _WRITTEN_HASHES:
        parts.extend(cmp.bare(key, item.hashes.get(name)))

    if item.dump_status is not DumpStatus.GOOD:
        parts.append(f'status {item.dump_status.value}')

    parts.extend(cmp.pairs('serial', item.serial, 'serial'))

    for name, digest in item.hashes.items():
        if name not in _HASHES.values():
            cmp.lose(LossKind.MOVED_FIELD, f'hashes.{name}', 'Written as a value of the file, which is read back as extra data')
            parts.extend(cmp.pairs(name, digest, f'hashes.{name}'))

    for key, value in item.extra.items():
        if key in _ITEM_FIELDS:
            cmp.lose(LossKind.DROPPED_FIELD, f'extra.{key}', 'The name is used by a standard value')
        else:
            parts.extend(cmp.pairs(key, value, f'extra.{key}'))

    return f'\t{item.kind.value} ( {" ".join(parts)} )'


def _entry_lines(entry: DatabaseEntry, cmp: _BlockWriter) -> Iterator[str]:
    cmp.at(entry.name)
    extra = dict(entry.extra)
    # Other values of the type of an entry, including `game`, are data of the entry, such as the board type of an ares
    # manifest, which are read back as such.
    tag = cast('str', extra.pop('type')) if extra.get('type') in _ENTRY_TYPES else 'game'

    standard: dict[str, str | None] = {
        'name': entry.name, 'description': entry.description, 'category': entry.category, 'cloneof': entry.parent,
    }
    serials = sorted(entry.serials)

    for key in ('description', 'category', 'cloneof', 'serial'):
        if key in extra and not (serials if key == 'serial' else standard[key]):
            cmp.lose(LossKind.MOVED_FIELD, f'extra.{key}', 'Written as the first value of its name, which is read back as standard data')

    if len(serials) > 1:
        cmp.lose(LossKind.MOVED_FIELD, 'serials', 'Serial numbers after the first are read back as extra data')

    if entry.support is not None:
        cmp.lose(LossKind.DROPPED_FIELD, 'support', 'ClrMamePro DAT files cannot hold support status')

    lines = [f'{tag} (']
    lines.extend(f'\t{line}' for key in ('name', 'description') for line in cmp.pairs(key, standard[key], key))
    before = {key: extra.pop(key) for key in _ENTRY_BEFORE if key in extra}
    after = {key: extra.pop(key) for key in _ENTRY_AFTER if key in extra}
    lines.extend(f'\t{line}' for key, value in before.items() if key in ('driverstatus', 'year', 'manufacturer')
                 for line in cmp.pairs(key, value, f'extra.{key}'))
    lines.extend(f'\t{line}' for key in ('category', 'cloneof') for line in cmp.pairs(key, standard[key], key))
    lines.extend(f'\t{line}' for key, value in before.items() if key not in ('driverstatus', 'year', 'manufacturer')
                 for line in cmp.pairs(key, value, f'extra.{key}'))
    lines.extend(f'\t{line}' for line in cmp.pairs('serial', tuple(serials), 'serials'))

    for name, identifier in entry.identifiers.items():
        cmp.lose(LossKind.MOVED_FIELD, f'identifiers.{name}', 'Written as a value of the entry, which is read back as extra data')
        lines.extend(f'\t{line}' for line in cmp.pairs(name, identifier, f'identifiers.{name}'))

    lines.extend(f'\t{line}' for key, value in extra.items() for line in cmp.pairs(key, value, f'extra.{key}'))
    lines.extend(_item_line(entry.name, item, cmp) for item in entry.items)
    cmp.at(entry.name)
    lines.extend(f'\t{line}' for key, value in after.items() for line in cmp.pairs(key, value, f'extra.{key}'))
    lines.extend((')', ''))
    return iter(lines)


class ClrMameProDAT(
    FileDatabase, WritableDatabase,
    name='ClrMamePro DAT file',
    id='clrmamepro-txt',
    aliases=frozenset({'clrmamepro'}),
    file_extensions=frozenset({'.dat', '.txt'}),
):
    '''A ClrMamePro text DAT file, as described for the module.

       The header is read from the `clrmamepro` block, which must come
       before any entries. Header values other than the standard ones,
       including nested blocks, are kept in the `extra` metadata. For entries, `cloneof` is the parent
       and `serial` is a serial number, and other values, including nested
       blocks other than `rom` and `disk`, are kept in the `extra` data, with `type` set to the kind of block for blocks other
       than `game`. For files, `crc`, `md5`, `sha1`, and `sha256` are the
       hashes and `status` is the dump status, and other values are kept
       in the `extra` data. Nested blocks are kept as mappings of their
       keys to their values, with the values of keys that appear more than
       once combined into a tuple, and blocks that appear more than once
       combined into a tuple of mappings in the same way.

       When written, the header is written as a `clrmamepro` block, with
       the attributes of the `clrmamepro` element of Logiqx XML DAT files
       among its values. Entries are written as `game`, `machine`, or
       `resource` blocks, following their `type`, with other values of
       `type`, including `game`, which is never read from a block, written
       as a `type` value. Their serial numbers are written
       as `serial` values and their identifiers as values named after
       them. Extra data is written as values named after it, with values
       with several parts written as repeated values, and mappings as
       nested blocks. `sample` files are written as `sample` values.'''
    __slots__ = ()

    HEADER_READ_SIZE: ClassVar[int] = 0x10000
    '''The number of bytes read to find the header before reading the whole file.'''

    @classmethod
    def _probe(cls: type[ClrMameProDAT], head: bytes) -> bool:
        tokens = _tokens(_decode(head, partial=True))
        first = next(tokens, None)
        second = next(tokens, None)

        return first is not None and second == ('(', False) and first[0] in _ENTRY_BLOCKS | {_HEADER_BLOCK} and not first[1]

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        '''Read the header from the `clrmamepro` block, if it is the first block in the file.

           Only as much of the file as is needed to read the first block is
           decoded, unless the block is longer than HEADER_READ_SIZE bytes.'''
        data = file.read(self.HEADER_READ_SIZE)

        try:
            block = _parse(_tokens(_decode(data, partial=True)), top=True, first=True)
        except InvalidFormat:
            block = _parse(_tokens(_decode(data + file.read())), top=True, first=True)

        header = block[0][1] if block and block[0][0] == _HEADER_BLOCK and isinstance(block[0][1], list) else []
        return _metadata(header)

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        return tuple(
            _entry(key, value)
            for key, value in _parse(_tokens(_decode(file.read())), top=True)
            if key in _ENTRY_BLOCKS and isinstance(value, list)
        )

    @classmethod
    def _write(
        cls: type[ClrMameProDAT],
        metadata: DatabaseMetadata,
        entries: Sequence[DatabaseEntry],
        target: WRBinary,
        flags: frozendict[str, CreateFlagValue],
        recorder: LossRecorder,
        /,
    ) -> None:
        cmp = _BlockWriter(recorder)
        write_all(target, ''.join(f'{line}\n' for line in _header_lines(metadata, cmp)).encode('utf-8'))

        for entry in entries:
            write_all(target, ''.join(f'{line}\n' for line in _entry_lines(entry, cmp)).encode('utf-8'))


#: The formats provided by this module.
FORMATS: Final = (
    ClrMameProDAT,
)

__all__: Final = (
    'ClrMameProDAT',
)
