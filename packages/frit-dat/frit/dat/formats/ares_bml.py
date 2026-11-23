# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Game databases and manifests in the ares BML format.'''

import re

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from frit.dat.base import FileDatabase
from frit.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, normalize_hashes
lazy from frit.core.types.format import InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import ClassVar, Final, Self

    from frit.core.types.file import ROBinary

_TOKEN: Final = re.compile(r'(?P<name>[a-zA-Z0-9+,.\-\x80-\U0010ffff]+)(?::(?P<text>.*)|=(?:"(?P<quoted>[^"]*)"|(?P<value>[^ "\t]*)))?')
_HEX: Final = re.compile(r'[0-9a-fA-F]+')
_SIZE: Final = re.compile(r'[0-9]+|0[xX][0-9a-fA-F]+')
_ROM_HASHES: Final = (('crc', 'crc32', 8), ('sha1', 'sha1', 40))
_STATUSES: Final = frozendict({status.value: status for status in DumpStatus})


@dataclass(kw_only=True, slots=True)
class _Node:
    '''A BML node with a scalar value and ordered children, including inline attributes.'''

    name: str
    value: str = ''
    children: list[_Node] = field(default_factory=list)

    def fields(self: Self) -> dict[str, str]:
        '''Return the first value for each immediate child name.'''
        return {child.name: child.value.strip() for child in reversed(self.children)}


def _line(text: str, number: int) -> _Node:
    '''Read a node and its inline attributes.'''
    nodes = []
    while text and not text.startswith('//'):
        match = _TOKEN.match(text)

        if match is None or (match.end() < len(text) and text[match.end()] != ' '):
            raise InvalidFormat(f'Invalid BML node on line {number}')

        name, value, quoted, unquoted = match.groups()
        nodes.append(_Node(name=name, value=value or quoted or unquoted or ''))
        text = text[match.end():].lstrip(' ')

    node, *attributes = nodes
    node.children = attributes
    return node


def _blocks(data: bytes) -> Iterator[_Node]:
    '''Yield top-level BML nodes with their descendants.'''
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise InvalidFormat('ares BML must be encoded in UTF-8') from exc

    stack: list[tuple[int, _Node]] = []

    for number, line in enumerate(text.split('\n'), 1):
        content = line.strip(' \t\r')

        if not content or content.startswith('//'):
            continue

        depth = len(line) - len(line.lstrip(' \t'))

        while stack and stack[-1][0] >= depth:
            indent, node = stack.pop()
            if not indent:
                yield node

        if content.startswith(':') and stack:
            parent = stack[-1][1]
            parent.value = f'{parent.value}\n{content[1:].lstrip()}'
            continue

        node = _line(content, number)

        if stack:
            stack[-1][1].children.append(node)
        elif depth:
            raise InvalidFormat(f'Unexpected BML indentation on line {number}')

        stack.append((depth, node))

    if stack:
        yield stack[0][1]


def _valid_hash(value: str, length: int) -> bool:
    return len(value) == length and _HEX.fullmatch(value) is not None


def _cartridge(fields: dict[str, str], name: str) -> tuple[EntryItem, ...]:
    '''Use the digest for the whole cartridge image. Board memory describes individual chips.'''
    sha256 = fields.get('sha256')

    if sha256 is None:
        return ()

    if not _valid_hash(sha256, 64):
        raise InvalidFormat(f'Invalid SHA-256 in ares game {name!r}')

    return (EntryItem(name=name, hashes=normalize_hashes({'sha256': sha256})),)


def _rom_groups(game: _Node) -> Iterator[Iterator[_Node]]:
    '''Yield the ROM records directly under a game and in each of its regions.'''
    yield (node for node in game.children if node.name == 'rom')

    for region in game.children:
        yield (node for node in region.children if node.name == 'rom')


def _rom_size(value: str | None) -> int | None:
    if value is None:
        return None

    if not _SIZE.fullmatch(value):
        raise InvalidFormat(f'Invalid ares ROM size {value!r}')

    try:
        return int(value, 16 if value.lower().startswith('0x') else 10)
    except ValueError as exc:
        raise InvalidFormat(f'Invalid ares ROM size {value!r}') from exc


def _rom_items(records: Iterator[_Node]) -> Iterator[EntryItem]:
    '''Read file loads in one region, adding continuation lengths to their file.'''
    fields: dict[str, str] = {}
    size = None

    for record in records:
        current = record.fields()
        operation = current.get('type')

        if operation == 'continue':
            continuation = _rom_size(current.get('size'))
            size = size + continuation if size is not None and continuation is not None else None
        elif current.get('name') and operation not in ('fill', 'reload'):
            if fields:
                yield _rom_item(fields, size)

            fields = current
            size = _rom_size(fields.get('size'))

    if fields:
        yield _rom_item(fields, size)


def _rom_item(fields: dict[str, str], size: int | None) -> EntryItem:
    hashes = {}

    for key, algorithm, length in _ROM_HASHES:
        if value := fields.get(key):
            if not _valid_hash(value, length):
                raise InvalidFormat(f'Invalid {algorithm} for ares ROM {fields["name"]!r}')

            hashes[algorithm] = value

    return EntryItem(
        name=fields['name'],
        size=size,
        hashes=normalize_hashes(hashes),
        dump_status=_STATUSES.get(fields.get('status', '').lower(), DumpStatus.GOOD),
    )


def _entry(game: _Node, *, per_rom: bool) -> DatabaseEntry:
    fields = game.fields()
    title = fields.get('title') or None
    name = fields.get('name') or title

    if name is None:
        raise InvalidFormat('Missing name and title in ares game')

    return DatabaseEntry(
        name=name,
        description=title,
        items=tuple(item for records in _rom_groups(game) for item in _rom_items(records)) if per_rom else _cartridge(fields, name),
        parent=fields.get('parent') or None,
        serials=frozenset((serial,)) if (serial := fields.get('serial')) else frozenset(),
        identifiers=frozendict({'id': identifier}) if (identifier := fields.get('id')) else frozendict(),
        extra=frozendict({key: fields[key] for key in ('board', 'label', 'region', 'revision', 'type') if fields.get(key)}),
    )


class _AresBML(FileDatabase, base=True):
    ''''Common BML parsing for ares whole-ROM and per-ROM manifests.'''

    __slots__ = ()
    PER_ROM: ClassVar[bool] = False

    @classmethod
    def _head(cls: type[_AresBML], head: bytes) -> Iterator[_Node]:
        '''Parse the probe without interpreting an incomplete final line.'''
        return _blocks(head.rpartition(b'\n')[0] if len(head) == cls.PROBE_SIZE else head)

    @classmethod
    def _probe(cls: type[_AresBML], head: bytes) -> bool:
        try:
            romset = False
            for block in cls._head(head):
                fields = block.fields()

                if block.name == 'database':
                    romset = bool(fields.get('romset'))
                elif block.name == 'game' and (fields.get('name') or fields.get('title')):
                    if 'sha256' in fields:
                        return not cls.PER_ROM and _valid_hash(fields['sha256'], 64)
                    if cls.PER_ROM and (
                        (romset and fields.get('board'))
                        or any(rom.fields().get('name') for records in _rom_groups(block) for rom in records)
                    ):
                        return True
        except InvalidFormat:
            return False

        return False

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        first = next(self._head(file.read(self.PROBE_SIZE)), None)
        fields = first.fields() if first is not None and first.name == 'database' else {}
        extra = {key: fields[key] for key in ('romset', 'drivers') if fields.get(key)}
        return DatabaseMetadata(version=fields.get('revision') or None, extra=frozendict(extra))

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        return tuple(_entry(block, per_rom=self.PER_ROM) for block in _blocks(file.read()) if block.name == 'game')


class AresBMLPerROM(
    _AresBML,
    name='ares BML per-ROM game manifest',
    id='ares-bml-per-rom',
    file_extensions=frozenset({'.bml'}),
):
    '''An ares Arcade or Vs. System manifest with hashes for individual ROM files.'''

    __slots__ = ()
    PER_ROM = True


class AresBMLWholeROM(
    _AresBML,
    name='ares BML whole-ROM game manifest',
    id='ares-bml-whole-rom',
    file_extensions=frozenset({'.bml'}),
):
    '''An ares cartridge manifest with a SHA-256 hash for the entire image.'''

    __slots__ = ()


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (AresBMLPerROM, AresBMLWholeROM)

__all__: Final = ('AresBMLPerROM', 'AresBMLWholeROM')
