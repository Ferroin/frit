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
   in entries are kept as extra data. This is the format written by ClrMamePro and by MAME
   with `-listinfo`, and used by libretro-database.'''

import re

from typing import TYPE_CHECKING

from frit.core.dat.base import FileDatabase
from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, normalize_hashes
lazy from frit.core.types.format import InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import ClassVar, Final, Self

    from frit.core.types.file import ROBinary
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


class ClrMameProDAT(
    FileDatabase,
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
       combined into a tuple of mappings in the same way.'''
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


#: The formats provided by this module.
FORMATS: Final = (
    ClrMameProDAT,
)

__all__: Final = (
    'ClrMameProDAT',
)
