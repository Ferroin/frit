# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Parsing of ClrMamePro DAT files, shared by the ClrMamePro and DOSCenter DAT formats.'''

import re

from typing import TYPE_CHECKING

from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, normalize_hashes
lazy from frit.core.types.format import InvalidFormat

lazy from ._placeholder import is_placeholder

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final

    from frit.core.types.info import InfoProp


type _Value = str | _Block
type _Block = list[tuple[str, _Value]]
_TOKEN: Final = re.compile(r'"([^"]*)"|([()])|([^\s()"]+)')
_ITEM_BLOCKS: Final = frozenset({'rom', 'disk'})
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


def _item(block: _Block, kind: ItemKind, *, placeholders: bool) -> EntryItem:
    fields, extra = _fields(block, _ITEM_FIELDS)
    size = fields.get('size')
    hashes = normalize_hashes({_HASHES[k]: v for k, v in fields.items() if k in _HASHES})

    if placeholders and is_placeholder(size, hashes):
        size = None
        hashes = frozendict()

    if size is not None and not size.isdigit():
        raise InvalidFormat(f'Invalid size {size!r}')

    return EntryItem(
        name=fields.get('name', ''),
        size=None if size is None else int(size),
        hashes=hashes,
        kind=kind,
        dump_status=_STATUSES.get(fields.get('status', 'good').lower(), DumpStatus.GOOD),
        serial=fields.get('serial'),
        extra=frozendict(extra),
    )


def _entry(key: str, block: _Block, *, placeholders: bool = False) -> DatabaseEntry:
    '''Convert an entry. With `placeholders`, files whose data is not recorded are recognized, as described for is_placeholder().'''
    fields, extra = _fields(block, _ENTRY_FIELDS, _ITEM_BLOCKS)
    items = []

    for item_key, value in block:
        if isinstance(value, list) and item_key in ('rom', 'disk'):
            items.append(_item(value, ItemKind(item_key), placeholders=placeholders))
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
