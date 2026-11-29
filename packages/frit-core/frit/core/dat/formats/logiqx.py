# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Logiqx XML DAT files.

   Logiqx XML DAT files, as described by the Logiqx `datafile.dtd`, have a
   `datafile` root element holding an optional `header` element and `game`
   or `machine` elements for the entries. The header holds `name`,
   `description`, `category`, `version`, `date`, `author`, `email`,
   `homepage`, `url`, and `comment` elements, and optional `clrmamepro` and
   `romcenter` elements whose attributes configure those tools. Entries are
   identified by their `name` attribute, with a `cloneof` attribute naming
   their parent, and hold `description`, `year`, `manufacturer`, and other
   elements describing them, along with `rom`, `disk`, and `sample`
   elements for their files. `rom` elements have `name`, `size`, `crc`,
   `md5`, `sha1`, `merge`, and `status` attributes, and `disk` elements the
   same apart from `size` and `crc`.

   Several producers extend the format. No-Intro adds `id` attributes to
   entries, and `sha256` and `serial` attributes to files, and Redump adds
   `category` elements to entries. These are supported, and any other
   attributes and elements are kept as extra data.

   The optional native parser accelerates entry loading. XML entity
   definitions and external references are rejected on both parsing paths.'''

import re

from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast

from frit.core.dat.base import FileDatabase
from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, normalize_hashes
lazy from frit.core.types.format import InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Final, Literal, Self

    from frit.core.types.file import ROBinary
    from frit.core.types.info import InfoProp


class _Element(Protocol):
    tag: str
    text: str | None
    attrib: dict[str, str]

    def __iter__(self: Self) -> Iterator[_Element]: ...

    def clear(self: Self) -> None: ...


class _ElementTree(Protocol):
    ParseError: type[Exception]

    def iterparse(self: Self, source: ROBinary, events: tuple[str, ...]) -> Iterator[tuple[str, _Element]]: ...


ETREE: Final = cast('_ElementTree', import_module('defusedxml.ElementTree'))
'''The defusedxml ElementTree module.'''

_ROOT: Final = 'datafile'
_HEADER: Final = 'header'
_ENTRIES: Final = frozenset({'game', 'machine'})
_HEADER_FIELDS: Final = ('name', 'description', 'version', 'date', 'author', 'homepage', 'url', 'comment', 'category')
_ENTRY_ATTRIBUTES: Final = frozenset({'name', 'cloneof', 'id'})
_ENTRY_FIELDS: Final = frozenset({'description', 'category'})
_ITEM_ATTRIBUTES: Final = frozenset({'name', 'size', 'crc', 'md5', 'sha1', 'sha256', 'status', 'serial'})
_HASHES: Final = frozendict({'crc': 'crc32', 'md5': 'md5', 'sha1': 'sha1', 'sha256': 'sha256'})
_STATUSES: Final = frozendict({status.value: status for status in DumpStatus})
_PROBE: Final = re.compile(rb'\A(?:\xef\xbb\xbf)?\s*(?:<!--.*?-->\s*|<[?!][^>]*>\s*)*<datafile[\s>]', re.DOTALL)


def _text(element: _Element) -> str:
    return (element.text or '').strip()


def _value(element: _Element) -> InfoProp:
    '''The text of an element without attributes, or else a mapping of its attributes and any text under `text`.'''
    if not element.attrib:
        return _text(element)

    value: dict[str | int, InfoProp] = {k: v for k, v in element.attrib.items()}

    if _text(element):
        value['text'] = _text(element)

    return frozendict(value)


def _children(element: _Element, known: frozenset[str] | tuple[str, ...]) -> tuple[dict[str, str], dict[str, InfoProp]]:
    '''Split the child elements of an element into the text of known elements and other data.

       Child elements with attributes are kept as mappings of their
       attributes, with their text, if any, under `text`. Values of
       elements that appear more than once are combined into a tuple.'''
    fields: dict[str, str] = {}
    extra: dict[str, list[InfoProp]] = {}

    for child in element:
        if child.tag in known and child.tag not in fields and not child.attrib:
            fields[child.tag] = _text(child)
        elif child.tag not in ('rom', 'disk', 'sample'):
            extra.setdefault(child.tag, []).append(_value(child))

    return fields, {k: v[0] if len(v) == 1 else tuple(v) for k, v in extra.items()}


def _item(element: _Element) -> EntryItem:
    attrib = element.attrib
    size = attrib.get('size')

    if size is not None and not size.isdigit():
        raise InvalidFormat(f'Invalid size {size!r}')

    return EntryItem(
        name=attrib.get('name', ''),
        size=None if size is None else int(size),
        hashes=normalize_hashes({_HASHES[k]: v for k, v in attrib.items() if k in _HASHES}),
        kind=ItemKind(element.tag),
        dump_status=_STATUSES.get(attrib.get('status', 'good').lower(), DumpStatus.GOOD),
        serial=attrib.get('serial'),
        extra=frozendict({k: v for k, v in attrib.items() if k not in _ITEM_ATTRIBUTES}),
    )


def _entry(element: _Element) -> DatabaseEntry:
    fields, extra = _children(element, _ENTRY_FIELDS)
    attrib = element.attrib
    items = tuple(_item(child) for child in element if child.tag in ('rom', 'disk', 'sample'))

    if element.tag != 'game':
        extra['type'] = element.tag

    return DatabaseEntry(
        name=attrib.get('name', ''),
        description=fields.get('description'),
        items=items,
        parent=attrib.get('cloneof'),
        category=fields.get('category'),
        serials=frozenset(item.serial for item in items if item.serial),
        identifiers=frozendict({'id': attrib['id']}) if 'id' in attrib else frozendict(),
        extra=frozendict({k: v for k, v in attrib.items() if k not in _ENTRY_ATTRIBUTES} | extra),
    )


def _elements(file: ROBinary, root_tag: str = _ROOT) -> Iterator[tuple[str, _Element]]:
    '''Yield the start of the root element and the ends of its children.

       Children are cleared from the root as they are yielded, so that the
       whole file never has to be held in memory.'''
    depth = 0
    root: _Element | None = None

    try:
        for event, element in ETREE.iterparse(file, events=('start', 'end')):
            if event == 'start':
                depth += 1

                if depth == 1:
                    if element.tag != root_tag:
                        raise InvalidFormat(f'Root element is {element.tag}, not {root_tag}')

                    root = element
                    yield event, element
            else:
                depth -= 1

                if depth == 1:
                    yield event, element

                    # The root element always starts before its children end.
                    assert root is not None
                    root.clear()
    except (ETREE.ParseError, ValueError) as exc:
        raise InvalidFormat(f'Invalid XML: {exc}') from exc


type _Declarations = dict[str, list[tuple[str, bool, str | None]]]


def _xml_declarations(prolog: bytes, root: str) -> _Declarations:
    '''Validate the XML prolog and collect the DTD's attribute declarations.'''
    from xml.parsers.expat import ParserCreate

    from frit.native.dat import DatXMLError

    declarations: _Declarations = {}

    def xml_decl(version: str, encoding: str | None, standalone: int) -> None:
        if version != '1.0' or (encoding is not None and encoding.lower() not in ('utf-8', 'utf8')):
            raise DatXMLError('The native DAT parser requires UTF-8 XML 1.0')

    def attribute_decl(tag: str, name: str, kind: str, default: str | None, required: int) -> None:
        if name == 'xmlns' or ':' in name:
            raise DatXMLError('The native DAT parser does not handle XML namespaces')
        declarations.setdefault(tag, []).append((name, kind == 'CDATA', default))

    def entity_decl(*args: object) -> None:
        raise DatXMLError('XML entity declarations are forbidden')

    parser = ParserCreate(namespace_separator='}')
    parser.XmlDeclHandler = xml_decl
    parser.AttlistDeclHandler = attribute_decl
    parser.EntityDeclHandler = entity_decl
    parser.UnparsedEntityDeclHandler = entity_decl
    parser.Parse(prolog + f'<{root}/>'.encode(), True)
    return declarations


def _load_xml_entries(
    file: ROBinary, root: Literal['datafile', 'mame'], entry: Callable[[_Element], DatabaseEntry],
) -> tuple[DatabaseEntry, ...]:
    '''Use the native entry parser when available, retaining the Python parser as a fallback.'''
    try:
        from frit.native.dat import DatXMLError, parse_xml
    except ImportError:
        pass
    else:
        from xml.parsers.expat import ExpatError

        position = file.tell()
        try:
            return parse_xml(file.read, root, _xml_declarations, DatabaseEntry, EntryItem, ItemKind, DumpStatus)
        except (DatXMLError, ExpatError):
            file.seek(position)

    return tuple(entry(element) for event, element in _elements(file, root) if event == 'end' and element.tag in _ENTRIES)


class LogiqxDAT(
    FileDatabase,
    name='Logiqx XML DAT file',
    id='logiqx-xml',
    aliases=frozenset({'logiqx'}),
    file_extensions=frozenset({'.dat', '.xml'}),
):
    '''A Logiqx XML DAT file, as described for the module.

       The header is read from the `header` element, with other header
       elements kept in the `extra` metadata. For entries, `cloneof` is the
       parent, `category` is the category, and the No-Intro `id` is kept as
       the `id` identifier. The serial numbers of the files of an entry are
       also the serial numbers of the entry. Other attributes and elements
       are kept in the `extra` data of the entry, with `type` set to the
       element name for elements other than `game`. For files, `crc`,
       `md5`, `sha1`, and `sha256` are the hashes, and other attributes are
       kept in the `extra` data.'''
    __slots__ = ()

    @classmethod
    def _probe(cls: type[LogiqxDAT], head: bytes) -> bool:
        return _PROBE.match(head) is not None

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        '''Read the metadata from the header, reading only as far as the end of the header.'''
        for event, element in _elements(file):
            if event == 'end' and element.tag == _HEADER:
                fields, extra = _children(element, _HEADER_FIELDS)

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

            if event == 'end':
                break

        return DatabaseMetadata()

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        return _load_xml_entries(file, _ROOT, _entry)


#: The formats provided by this module.
FORMATS: Final = (
    LogiqxDAT,
)

__all__: Final = (
    'LogiqxDAT',
)
