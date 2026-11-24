# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''openMSX software database XML files.'''

import re

from typing import TYPE_CHECKING

from frit.dat.base import FileDatabase
from frit.dat.types import DumpStatus
lazy from frit.dat.types import DatabaseEntry, DatabaseMetadata, EntryItem, normalize_hashes

lazy from .logiqx import _elements, _text, _value

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final, Self

    from frit.core.types.file import ROBinary
    from frit.core.types.info import InfoProp

    from .logiqx import _Element

_ROOT: Final = 'softwaredb'
_ROM_TAGS: Final = frozenset({'rom', 'megarom', 'sccpluscart'})
_HASH_ALGOS: Final = frozenset({'sha1', 'crc32'})
_STATUSES: Final = frozendict({'bad': DumpStatus.BAD, 'verified': DumpStatus.VERIFIED})
_PROBE: Final = re.compile(rb'\A(?:\xef\xbb\xbf)?\s*(?:<!--.*?-->\s*|<[?!][^>]*>\s*)*<softwaredb(?=[\s/>])', re.DOTALL)


def _item(element: _Element, title: str, original: InfoProp = None) -> EntryItem:
    hashes = {'sha1': element.attrib.get('sha1')}
    extra: dict[str, InfoProp] = {key: value for key, value in element.attrib.items() if key != 'sha1'}

    if original is not None:
        extra['original'] = original

    if element.tag != 'rom':
        extra['media_type'] = element.tag

    for child in element:
        if child.tag == 'hash':
            algo = child.attrib.get('algo', 'sha1').lower()

            if algo in _HASH_ALGOS:
                hashes[algo] = _text(child)
        else:
            extra[child.tag] = _value(child)

    return EntryItem(
        name=title,
        hashes=normalize_hashes(hashes),
        dump_status=_STATUSES.get(element.attrib.get('status', '').lower(), DumpStatus.GOOD),
        extra=frozendict(extra),
    )


def _items(software: _Element, title: str) -> Iterator[EntryItem]:
    for element in software:
        if element.tag in _ROM_TAGS:
            yield _item(element, title)
        elif element.tag == 'dump':
            # The dump can describe provenance separately from the ROM.
            original = next((_value(child) for child in element if child.tag == 'original'), None)

            yield from (_item(child, title, original) for child in element if child.tag in _ROM_TAGS)


def _entries(software: _Element) -> Iterator[DatabaseEntry]:
    fields = dict(software.attrib)

    for child in software:
        if child.tag != 'dump' and child.tag not in _ROM_TAGS:
            fields.setdefault(child.tag, _text(child))

    title = fields.pop('title', '')
    genmsxid = fields.pop('genmsxid', '')

    identifiers = frozendict({'genmsxid': genmsxid}) if genmsxid else frozendict()
    extra: frozendict[str, InfoProp] = frozendict(fields)
    items = tuple(_items(software, title))

    # Each dump is an alternative; FRIT matches the items of an entry as a set.
    for item in items or (None,):
        yield DatabaseEntry(
            name=title,
            items=(item,) if item is not None else (),
            identifiers=identifiers,
            extra=extra,
        )


class OpenMSXXML(
    FileDatabase,
    name='openMSX XML software database',
    id='openmsx-xml',
    file_extensions=frozenset({'.xml'}),
):
    '''An openMSX software database with a softwaredb root and software entries.

       Legacy databases describe software and ROMs with child elements.
       Current databases use attributes on software and rom elements.
       Each ROM variant is a separate entry named by the software title.
       The root attributes are kept as extra metadata. XML entities and
       external references are forbidden.'''
    __slots__ = ()

    @classmethod
    def _probe(cls: type[OpenMSXXML], head: bytes) -> bool:
        if head.startswith((b'\xff\xfe', b'\xfe\xff')):
            head = head.decode('utf-16', errors='ignore').encode('utf-8')

        return _PROBE.match(head) is not None

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        elements = _elements(file, _ROOT)
        _, root = next(elements)
        return DatabaseMetadata(extra=frozendict(root.attrib))

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        return tuple(
            entry
            for event, element in _elements(file, _ROOT)
            if event == 'end' and element.tag == 'software'
            for entry in _entries(element)
        )


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    OpenMSXXML,
)

__all__: Final = (
    'OpenMSXXML',
)
