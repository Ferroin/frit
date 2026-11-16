# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.dat.types.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.types.frozen',
    'frit.dat.types',
    'typing',
)

from typing import TYPE_CHECKING

from frit.core.types.frozen import frozendict
from frit.dat.types import FILE_HASHES, DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, SupportStatus, normalize_hashes

if TYPE_CHECKING:
    from typing import Final


def test_file_hashes() -> None:
    '''The file hashes MUST be listed strongest first with the names used by frit.core.'''
    assert FILE_HASHES == ('sha256', 'sha1', 'md5', 'crc32')


def test_normalize_hashes() -> None:
    '''Hash values MUST be stripped and lowercased, and missing or empty values dropped.'''
    assert normalize_hashes({'crc32': ' ABCDEF01 ', 'md5': None, 'sha1': '  '}) == {'crc32': 'abcdef01'}


def test_defaults() -> None:
    '''Optional fields MUST default to missing or empty values.'''
    item = EntryItem(name='game.bin')
    entry = DatabaseEntry(name='Game')

    assert (item.size, item.hashes, item.kind, item.dump_status, item.support, item.serial) == (
        None, frozendict(), ItemKind.ROM, DumpStatus.GOOD, None, None,
    )
    assert (entry.items, entry.parent, entry.serials, entry.identifiers, entry.support) == ((), None, frozenset(), frozendict(), None)
    assert DatabaseMetadata().name is None


def test_info() -> None:
    '''The info of entries, files, and metadata MUST hold all of their fields.'''
    item = EntryItem(name='game.bin', size=4, hashes=frozendict({'crc32': '00000000'}), serial='ABC', extra=frozendict({'merge': 'x'}))
    entry = DatabaseEntry(
        name='Game', description='A game', items=(item,), parent='Parent', category='Games',
        serials=frozenset({'ABC'}), identifiers=frozendict({'game_id': '1'}), support=SupportStatus.NO_CONTENT,
    )
    metadata = DatabaseMetadata(name='DB', version='1', extra=frozendict({'email': 'none'}))

    assert item.info == {
        'name': 'game.bin', 'size': 4, 'hashes': {'crc32': '00000000'}, 'kind': ItemKind.ROM, 'dump_status': DumpStatus.GOOD,
        'support': None, 'serial': 'ABC', 'extra': {'merge': 'x'},
    }
    assert entry.info == {
        'name': 'Game', 'description': 'A game', 'items': (item.info,), 'parent': 'Parent', 'category': 'Games',
        'serials': frozenset({'ABC'}), 'identifiers': {'game_id': '1'}, 'support': SupportStatus.NO_CONTENT, 'extra': {},
    }
    assert metadata.info == {
        'name': 'DB', 'description': None, 'version': '1', 'date': None, 'author': None, 'homepage': None, 'url': None,
        'comment': None, 'category': None, 'extra': {'email': 'none'},
    }
    assert metadata.json
