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
   definitions and external references are rejected on both parsing paths.

   Files are written as UTF-8 encoded XML 1.0. Where data is placed is
   decided by the names of the fields, from the elements and attributes of
   the Logiqx DTD and the extensions to it written by SabreTools, rather
   than by where the data was read from, so that data converted from other
   formats is written where other tools expect it.'''

import re

from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast

from frit.core.dat.base import FileDatabase
from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, normalize_hashes
from frit.core.dat.write import WritableDatabase
from frit.core.file.node import CreateFlag
lazy from frit.core.dat.write import LossKind, fallback_text, scalar_text
lazy from frit.core.types.format import InvalidFormat
lazy from frit.core.util import write_all

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence
    from typing import Final, Literal, Self

    from frit.core.dat.write import LossRecorder
    from frit.core.file.node import CreateFlagValue
    from frit.core.types.file import ROBinary, WRBinary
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


_DOCTYPE: Final = '<!DOCTYPE datafile PUBLIC "-//Logiqx//DTD ROM Management Datafile//EN" "http://www.logiqx.com/Dats/datafile.dtd">'
_XML_NAME: Final = re.compile(r'\A[A-Za-z_][A-Za-z0-9._-]*\Z')
_INVALID_XML: Final = re.compile('[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]')
_WRITTEN_HASHES: Final = (('crc32', 'crc'), ('md5', 'md5'), ('sha1', 'sha1'), ('sha256', 'sha256'))

# Elements of the header, in the order they are written. Other header data is written after them as elements.
_HEADER_ORDER: Final = (
    'id', 'name', 'description', 'rootdir', 'category', 'version', 'date', 'author', 'email', 'homepage', 'url', 'comment',
    'type', 'subset', 'clrmamepro', 'romcenter', 'romvault',
)
# Values of the ClrMamePro header that the Logiqx DTD holds as attributes of the `clrmamepro` element.
_CLRMAMEPRO_ATTRIBUTES: Final = ('header', 'forcemerging', 'forcenodump', 'forcepacking')
# Attributes of entries, in the order they are written, apart from `name`, `cloneof`, and `id`, which come from the entry itself.
_ENTRY_ATTRIBUTE_ORDER: Final = (
    'sourcefile', 'isbios', 'isdevice', 'ismechanical', 'romof', 'sampleof', 'board', 'rebuildto', 'cloneofid', 'runnable', 'type',
)
# Child elements of entries written before their files, in order. Other data not listed here is written after these.
_ENTRY_ELEMENTS_BEFORE: Final = ('comment', 'year', 'manufacturer', 'publisher', 'serial', 'version', 'release', 'biosset')
# Child elements of entries written after their files, in order.
_ENTRY_ELEMENTS_AFTER: Final = (
    'archive', 'media', 'device_ref', 'chip', 'display', 'video', 'sound', 'input', 'dipswitch', 'configuration', 'port',
    'adjuster', 'driver', 'feature', 'device', 'slot', 'softwarelist', 'ramoption', 'trurip',
)
# Types read from the element of an entry. Entries read from `game` elements have no type, so a type of `game` is data.
_ENTRY_TYPES: Final = frozenset({'machine'})


_ESCAPES: Final = frozendict({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', '\t': '&#9;', '\n': '&#10;', '\r': '&#13;'})
_TEXT_SPECIAL: Final = re.compile('[&<>\r]')
_ATTRIBUTE_SPECIAL: Final = re.compile('[&<>"\t\n\r]')


def _escape(text: str) -> str:
    '''Escape text for use as element content, keeping carriage returns from being normalized away.'''
    return _TEXT_SPECIAL.sub(lambda match: _ESCAPES[match.group()], text)


def _quote(text: str) -> str:
    '''Quote text for use as an attribute value, keeping whitespace characters from being normalized to spaces.'''
    return '"' + _ATTRIBUTE_SPECIAL.sub(lambda match: _ESCAPES[match.group()], text) + '"'


def _clean(text: str, recorder: LossRecorder, field: str, *, entry: str | None = None, item: str | None = None) -> str:
    '''Replace characters that XML 1.0 cannot hold with U+FFFD, recording the change.'''
    cleaned = _INVALID_XML.sub('�', text)

    if cleaned != text:
        recorder.record(LossKind.CHANGED_VALUE, field, 'Characters that XML cannot hold were replaced with U+FFFD', entry=entry, item=item)

    return cleaned


class _XMLWriter:
    '''Formats the elements of one Logiqx XML DAT file, recording what cannot be written.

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

    def text(self: Self, value: str, field: str) -> str:
        '''Return a value escaped for use as element text.'''
        return _escape(_clean(value, self.__recorder, field, entry=self.__entry, item=self.__item))

    def scalar(self: Self, value: InfoProp, field: str) -> str | None:
        '''Return the text of a single value, or None for a value that is missing.

           Values that are not single values are written as their string
           representation, recording the change.'''
        if value is None:
            return None

        text = scalar_text(value)

        if text is None:
            text, detail = fallback_text(value)
            self.lose(LossKind.CHANGED_VALUE, field, detail)

        return text

    def attributes(self: Self, pairs: Iterator[tuple[str, InfoProp]], field: str) -> str:
        '''Format attributes, leaving out missing values and recording those that cannot be attributes.'''
        ret = []
        seen = set()

        for name, value in pairs:
            if value is None:
                continue

            if name in seen:
                self.lose(LossKind.DROPPED_FIELD, f'{field}.{name}', 'Another value was already written as this attribute')
                continue

            seen.add(name)

            if not _XML_NAME.match(name):
                self.lose(LossKind.DROPPED_FIELD, f'{field}.{name}', 'The name cannot be used as an XML attribute name')
                continue

            if isinstance(value, (tuple, list, frozendict, dict)):
                self.lose(LossKind.DROPPED_FIELD, f'{field}.{name}', 'Several values cannot be written as a single attribute')
                continue

            text = self.scalar(value, f'{field}.{name}')
            assert text is not None
            ret.append(f' {name}={_quote(_clean(text, self.__recorder, f"{field}.{name}", entry=self.__entry, item=self.__item))}')

        return ''.join(ret)

    def element(self: Self, name: str, value: InfoProp, indent: str, field: str) -> Iterator[str]:
        '''Yield the lines of the elements holding a value.

           Single values are written as element text, and tuples and lists
           as repeated elements. Mappings are written as elements whose
           attributes are the single values of the mapping, with any value
           under `text` as the element text. Other values of a mapping are
           written as child elements, which the Logiqx DTD does not define
           and which are not read back as part of the mapping, so they are
           recorded as moved.'''
        if value is None:
            return

        if not _XML_NAME.match(name):
            self.lose(LossKind.DROPPED_FIELD, field, 'The name cannot be used as an XML element name')
            return

        match value:
            case tuple() | list():
                for part in value:
                    yield from self.element(name, part, indent, field)
            case frozendict() | dict():
                mapping = cast('Mapping[str | int, InfoProp]', value)
                simple = [(str(k), v) for k, v in mapping.items() if k != 'text' and not isinstance(v, (tuple, list, frozendict, dict))]
                nested = [(str(k), v) for k, v in mapping.items() if isinstance(v, (tuple, list, frozendict, dict))]
                attributes = self.attributes(iter(simple), field)
                body = self.scalar(mapping.get('text'), f'{field}.text')
                text = '' if body is None else self.text(body, f'{field}.text')

                if nested:
                    self.lose(LossKind.MOVED_FIELD, field, 'Nested values were written as child elements, which are not read back')
                    yield f'{indent}<{name}{attributes}>{text}'

                    for key, child in nested:
                        yield from self.element(key, child, indent + '\t', f'{field}.{key}')

                    yield f'{indent}</{name}>'
                elif text:
                    yield f'{indent}<{name}{attributes}>{text}</{name}>'
                else:
                    yield f'{indent}<{name}{attributes}/>'
            case _:
                scalar = self.scalar(value, field)
                assert scalar is not None
                yield f'{indent}<{name}>{self.text(scalar, field)}</{name}>'


def _ordered(extra: Mapping[str, InfoProp], order: Sequence[str]) -> Iterator[tuple[str, InfoProp]]:
    '''Yield the values of `extra` named in `order`, in that order.'''
    return ((key, extra[key]) for key in order if key in extra)


def _header_lines(metadata: DatabaseMetadata, xml: _XMLWriter) -> Iterator[str]:
    xml.at(None)
    extra = dict(metadata.extra)
    clrmamepro: dict[str | int, InfoProp] = {key: extra.pop(key) for key in _CLRMAMEPRO_ATTRIBUTES if key in extra}

    if clrmamepro:
        existing = extra.get('clrmamepro')

        if isinstance(existing, frozendict):
            extra['clrmamepro'] = frozendict(existing | clrmamepro)
        elif existing is None:
            extra['clrmamepro'] = frozendict(clrmamepro)
        else:
            extra.update({str(key): value for key, value in clrmamepro.items()})

    fields: dict[str, InfoProp] = {
        'name': metadata.name, 'description': metadata.description, 'category': metadata.category, 'version': metadata.version,
        'date': metadata.date, 'author': metadata.author, 'homepage': metadata.homepage, 'url': metadata.url,
        'comment': metadata.comment,
    }
    values = {key: value for key, value in fields.items() if value is not None} | extra
    lines = [
        line
        for key, value in (*_ordered(values, _HEADER_ORDER), *((k, v) for k, v in values.items() if k not in _HEADER_ORDER))
        for line in xml.element(key, value, '\t\t', f'metadata.{key}')
    ]

    if lines:
        yield '\t<header>'
        yield from lines
        yield '\t</header>'


def _item_lines(entry: str, item: EntryItem, xml: _XMLWriter) -> Iterator[str]:
    xml.at(entry, item.name)
    pairs: list[tuple[str, InfoProp]] = [('name', item.name)]

    if item.kind is ItemKind.SAMPLE:
        dropped = [name for name, present in (('size', item.size is not None), ('hashes', bool(item.hashes)),
                                              ('dump_status', item.dump_status is not DumpStatus.GOOD), ('serial', item.serial is not None),
                                              ('extra', bool(item.extra))) if present]

        for name in dropped:
            xml.lose(LossKind.DROPPED_FIELD, name, 'Samples only have a name in Logiqx XML DAT files')
    else:
        pairs.append(('size', item.size))
        pairs.extend((attribute, item.hashes.get(name)) for name, attribute in _WRITTEN_HASHES)

        for name, value in item.hashes.items():
            if name not in _HASHES.values():
                xml.lose(LossKind.MOVED_FIELD, f'hashes.{name}', 'Written as an attribute, which is read back as extra data')
                pairs.append((name, value))

        pairs.append(('status', None if item.dump_status is DumpStatus.GOOD else item.dump_status.value))
        pairs.append(('serial', item.serial))
        pairs.extend((key, value) for key, value in item.extra.items() if key not in _ITEM_ATTRIBUTES)

        for key in item.extra:
            if key in _ITEM_ATTRIBUTES:
                xml.lose(LossKind.DROPPED_FIELD, f'extra.{key}', 'The name is used by a standard attribute')

    if item.support is not None:
        xml.lose(LossKind.DROPPED_FIELD, 'support', 'Logiqx XML DAT files cannot hold support status')

    yield f'\t\t<{item.kind.value}{xml.attributes(iter(pairs), "item")}/>'


def _entry_lines(entry: DatabaseEntry, xml: _XMLWriter) -> Iterator[str]:
    xml.at(entry.name)
    extra = dict(entry.extra)
    tag = 'game'
    attributes: list[tuple[str, InfoProp]] = [('name', entry.name)]

    # The type of an entry read from a ClrMamePro DAT file or another Logiqx XML DAT file is its block or element, other
    # than `game`, which is not recorded. Other values are data of the entry, such as the board type of an ares manifest,
    # written as the SabreTools `type` attribute.
    if extra.get('type') == 'resource':
        xml.lose(LossKind.CHANGED_VALUE, 'extra.type', 'A resource was written as a game with isbios="yes"')
        del extra['type']
        extra.setdefault('isbios', 'yes')
    elif extra.get('type') in _ENTRY_TYPES:
        tag = cast('str', extra.pop('type'))

    attributes.append(('cloneof', entry.parent))
    identifiers = dict(entry.identifiers)
    attributes.append(('id', identifiers.pop('id', None)))

    attributes.extend(
        (key, extra.pop(key)) for key in _ENTRY_ATTRIBUTE_ORDER if key in extra and scalar_text(extra[key]) is not None
    )

    for name, identifier in identifiers.items():
        xml.lose(LossKind.MOVED_FIELD, f'identifiers.{name}', 'Written as an attribute, which is read back as extra data')
        attributes.append((name, identifier))

    for key in ('name', 'cloneof', 'id'):
        if key in extra:
            xml.lose(LossKind.MOVED_FIELD, f'extra.{key}', 'Written as an element, as the attribute is used for other data')

    item_serials = {item.serial for item in entry.items if item.serial}
    entry_serials = sorted(entry.serials - item_serials)

    if entry_serials:
        xml.lose(LossKind.MOVED_FIELD, 'serials', 'Written as serial elements, which are read back as extra data')
        existing = extra.pop('serial', ())
        extra['serial'] = (*(existing if isinstance(existing, tuple) else (existing,)), *entry_serials)

    if entry.support is not None:
        xml.lose(LossKind.DROPPED_FIELD, 'support', 'Logiqx XML DAT files cannot hold support status')

    before = dict(_ordered(extra, _ENTRY_ELEMENTS_BEFORE))
    after = dict(_ordered(extra, _ENTRY_ELEMENTS_AFTER))
    others = {key: value for key, value in extra.items() if key not in before and key not in after}

    yield f'\t<{tag}{xml.attributes(iter(attributes), "entry")}>'
    yield from xml.element('comment', before.pop('comment', None), '\t\t', 'extra.comment')
    yield from xml.element('description', entry.description, '\t\t', 'description')
    yield from xml.element('category', entry.category, '\t\t', 'category')

    for key, value in (*before.items(), *others.items()):
        yield from xml.element(key, value, '\t\t', f'extra.{key}')

    for item in entry.items:
        yield from _item_lines(entry.name, item, xml)

    xml.at(entry.name)

    for key, value in after.items():
        yield from xml.element(key, value, '\t\t', f'extra.{key}')

    yield f'\t</{tag}>'


class LogiqxDAT(
    FileDatabase, WritableDatabase,
    name='Logiqx XML DAT file',
    id='logiqx-xml',
    aliases=frozenset({'logiqx'}),
    file_extensions=frozenset({'.dat', '.xml'}),
    write_flags=frozendict({
        'doctype': CreateFlag(type=bool, default=True, doc='Write the DOCTYPE declaration of the Logiqx DTD.'),
    }),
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
       kept in the `extra` data.

       When written, header fields and extra metadata are written as
       elements of the `header` element, apart from the `header`,
       `forcemerging`, `forcenodump`, and `forcepacking` values of
       ClrMamePro DAT files, which are written as attributes of its
       `clrmamepro` element. Entries are written as `game` or `machine`
       elements, following their `type`, with `resource` entries of
       ClrMamePro DAT files written as `game` elements with `isbios` set
       to `yes`. Other values of `type`, including `game`, which is never
       read from an element, are written as the `type` attribute. Extra data of entries named after an attribute of the
       Logiqx DTD or its SabreTools extensions is written as attributes,
       and other extra data as child elements, in DTD order where the DTD
       defines one. Identifiers other than `id` are written as attributes
       named after them. Extra data of files is written as attributes. Serial
       numbers of an entry that none of its files have are written as
       `serial` elements. Values with several parts are written as
       repeated elements, and mappings as elements with attributes.

       The `doctype` flag selects whether the DOCTYPE declaration of the
       Logiqx DTD is written; it is by default.'''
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

    @classmethod
    def _write(
        cls: type[LogiqxDAT],
        metadata: DatabaseMetadata,
        entries: Sequence[DatabaseEntry],
        target: WRBinary,
        flags: frozendict[str, CreateFlagValue],
        recorder: LossRecorder,
        /,
    ) -> None:
        xml = _XMLWriter(recorder)
        lines = ['<?xml version="1.0" encoding="UTF-8"?>']

        if flags['doctype']:
            lines.append(_DOCTYPE)

        lines.append('<datafile>')
        lines.extend(_header_lines(metadata, xml))
        write_all(target, ('\n'.join(lines) + '\n').encode('utf-8'))

        for entry in entries:
            write_all(target, ''.join(f'{line}\n' for line in _entry_lines(entry, xml)).encode('utf-8'))

        write_all(target, b'</datafile>\n')


#: The formats provided by this module.
FORMATS: Final = (
    LogiqxDAT,
)

__all__: Final = (
    'LogiqxDAT',
)
