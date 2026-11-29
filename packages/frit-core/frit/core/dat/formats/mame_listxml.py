# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''MAME XML machine lists, as written by `mame -listxml`.

   The list has a `mame` root element, whose `build` attribute names the
   version of MAME that wrote it, usually preceded by an internal document
   type declaration describing the list. It holds one `machine` element
   for each machine, or `game` element in lists written by MAME before
   0.162, identified by its `name` attribute, with a `cloneof` attribute
   naming its parent. Machines hold `description`, `year`, and
   `manufacturer` elements, `rom`, `disk`, and `sample` elements for their
   files, and elements describing their emulated hardware, such as
   `chip`, `display`, `input`, and `dipswitch`. `rom` elements have
   `name`, `size`, `crc`, `sha1`, `merge`, `region`, `offset`, `bios`,
   `optional`, and `status` attributes, and `disk` elements the same
   apart from `size`, `crc`, and `offset`.

   The elements describing the emulated hardware are left out, as they
   are large and do not describe the files of a machine. The other
   attributes and elements are kept as extra data.

   Files are parsed with defusedxml, which rejects entity definitions and
   external references.'''

import re

from typing import TYPE_CHECKING

from frit.core.dat.base import FileDatabase
lazy from frit.core.dat.types import DatabaseEntry, DatabaseMetadata

lazy from .logiqx import _children, _elements, _item

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.types.file import ROBinary

    from .logiqx import _Element

_ROOT: Final = 'mame'
_ENTRIES: Final = frozenset({'game', 'machine'})
_FILES: Final = ('rom', 'disk', 'sample')
_ENTRY_ATTRIBUTES: Final = frozenset({'name', 'cloneof'})
_ENTRY_FIELDS: Final = frozenset({'description'})
_KEPT: Final = frozenset({'year', 'manufacturer', 'driver', 'biosset', 'device_ref', 'feature', 'softwarelist'})
_PROBE: Final = re.compile(
    rb'\A(?:\xef\xbb\xbf)?\s*(?:<!--.*?-->\s*|<\?[^>]*>\s*)*(?:<!DOCTYPE\s+mame[\s\[>]|<mame[\s>])', re.DOTALL,
)


def _entry(element: _Element) -> DatabaseEntry:
    fields, extra = _children(element, _ENTRY_FIELDS)
    attrib = element.attrib

    return DatabaseEntry(
        name=attrib.get('name', ''),
        description=fields.get('description'),
        items=tuple(_item(child) for child in element if child.tag in _FILES),
        parent=attrib.get('cloneof'),
        extra=frozendict(
            {k: v for k, v in attrib.items() if k not in _ENTRY_ATTRIBUTES} | {k: v for k, v in extra.items() if k in _KEPT},
        ),
    )


class MAMEListXML(
    FileDatabase,
    name='MAME XML machine list',
    id='mame-listxml',
    file_extensions=frozenset({'.xml'}),
):
    '''A MAME XML machine list, as described for the module.

       The metadata names MAME, with the `build` attribute of the root
       element as the version, and its other attributes kept in the
       `extra` metadata. For entries, `cloneof` is the parent. Other
       attributes, and the `year`, `manufacturer`, `driver`, `biosset`,
       `device_ref`, `feature`, and `softwarelist` elements, are kept in
       the `extra` data of the entry. For files, `crc` and `sha1` are the
       hashes, and other attributes are kept in the `extra` data.'''
    __slots__ = ()

    @classmethod
    def _probe(cls: type[MAMEListXML], head: bytes) -> bool:
        return _PROBE.match(head) is not None

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        '''Read the metadata from the attributes of the root element, reading only as far as its start.'''
        # The start of the root element is always yielded first, unless the file is not a valid machine list.
        _event, root = next(_elements(file, _ROOT))
        build = root.attrib.get('build')

        return DatabaseMetadata(
            name='MAME',
            description=f'MAME {build}' if build else 'MAME',
            version=build,
            extra=frozendict({k: v for k, v in root.attrib.items() if k != 'build'}),
        )

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        return tuple(_entry(element) for event, element in _elements(file, _ROOT) if event == 'end' and element.tag in _ENTRIES)


#: The formats provided by this module.
FORMATS: Final = (
    MAMEListXML,
)

__all__: Final = (
    'MAMEListXML',
)
