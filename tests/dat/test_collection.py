# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.dat.collection, using the test database format from conftest.py.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.types.exceptions',
    'frit.dat.collection',
    'frit.dat.match',
    'gzip',
    'pytest',
    'typing',
    'zipfile',
)

import gzip

from typing import TYPE_CHECKING, cast
from zipfile import ZipFile

import pytest

from frit.core.types.exceptions import FRITException
from frit.dat import collection
from frit.dat.collection import DatabaseCollection, ScanError
from frit.dat.match import MatchKind, MatchSubject

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.core.rom.base import ROM
    from frit.dat.base import FileDatabase


def _db(name: str, *lines: str) -> bytes:
    return '\n'.join(('FRITTESTDB', f'name={name}', *lines)).encode('utf-8') + b'\n'


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / 'dats'
    (root / 'sub').mkdir(parents=True)
    (root / 'b.testdb').write_bytes(_db('B'))
    (root / 'a.testdb.gz').write_bytes(gzip.compress(_db('A')))
    (root / 'notes.txt').write_text('not a database\n')
    (root / 'sub' / 'c.testdb').write_bytes(_db('C'))

    with ZipFile(root / 'pack.zip', 'w') as output:
        output.writestr('d.testdb', _db('D'))
        output.writestr('e.testdb', _db('E'))
        output.writestr('readme.txt', 'not a database\n')

    return root


def test_scan(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Scanning MUST load every database in sorted order, including those in archives and subdirectories.'''
    root = _tree(tmp_path)
    found = DatabaseCollection.scan(root)

    assert [database.name for database in found] == ['A', 'B', 'D', 'E', 'C']
    assert all(isinstance(database, test_format) for database in found)
    assert cast('FileDatabase', found[2]).path == root / 'pack.zip' / 'd.testdb'
    assert found.errors == ()
    assert [database.name for database in DatabaseCollection.scan(root, recursive=False)] == ['A', 'B', 'D', 'E']
    assert [database.name for database in DatabaseCollection.scan(root / 'b.testdb')] == ['B']
    assert [database.name for database in DatabaseCollection.scan(root, skip_container_formats=('zip', 'gzip'))] == ['B', 'C']
    assert len(DatabaseCollection.scan(root, skip_formats=('frit-test-db',))) == 0


def test_scan_errors(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Databases that cannot be loaded MUST be recorded as errors, or raised if strict, and unreadable files skipped.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'bad.testdb').write_bytes(b'FRITTESTDB\nname=\xff\n')
    (root / 'good.testdb').write_bytes(_db('Good'))
    found = DatabaseCollection.scan(root)

    assert [database.name for database in found] == ['Good']
    assert [error.path for error in found.errors] == [root / 'bad.testdb']
    assert isinstance(found.errors[0].error, UnicodeDecodeError)
    assert found.errors[0].info == {'path': root / 'bad.testdb', 'error': str(found.errors[0].error)}

    with pytest.raises(UnicodeDecodeError):
        DatabaseCollection.scan(root, strict=True)

    def broken(*args: object) -> None:
        raise FRITException('broken')

    monkeypatch.setattr(collection, '_detect', broken)
    assert len(DatabaseCollection.scan(root)) == 0


def test_collection(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Collections MUST act as immutable sequences of databases that can be combined and searched by name.'''
    root = _tree(tmp_path)
    first = DatabaseCollection.scan(root, recursive=False)
    error = ScanError(path=root, error=ValueError('x'))
    second = DatabaseCollection([test_format(root / 'sub' / 'c.testdb')], errors=[error])
    combined = first + second

    assert [database.name for database in combined] == ['A', 'B', 'D', 'E', 'C']
    assert combined.errors == (error,)
    assert combined[1:3] == (first[1], first[2])
    assert combined.by_name('C') == (second[0],)
    assert combined.by_name('missing') == ()
    assert first.__add__(object()) is NotImplemented
    assert combined.info == {'databases': ('A', 'B', 'D', 'E', 'C'), 'errors': (error.info,)}
    assert len(DatabaseCollection()) == 0


def test_match(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Matches from every database MUST be combined, strongest first and then in database order.'''
    root = tmp_path / 'dats'
    root.mkdir()
    (root / 'a.testdb').write_bytes(_db('A', 'entry|Game|||', 'item|game.bin|1|crc32=00000000|||'))
    (root / 'b.testdb').write_bytes(_db('B', 'entry|Serial||SER-1|', 'item|x.bin|1|crc32=00000000|||'))
    (root / 'c.testdb').write_bytes(_db('C', 'entry|Other|||', 'item|game.bin|1|crc32=00000000|||'))
    found = DatabaseCollection.scan(root)

    class FakeROM:
        path = root / 'game.bin'
        serial = 'SER-1'
        hashes = {'retroachievements_hash': '', 'libretro_crc': ''}
        match_views = ()
        match_unreproducible: frozenset[str] = frozenset()

    subject = MatchSubject(cast('ROM', FakeROM()))

    assert [(match.database.name, match.kind) for match in found.match_subject(subject)] == [('B', MatchKind.IDENTIFIER)]
    assert [(match.database.name, match.kind) for match in found.match_subject(subject, minimum=MatchKind.NAME)] == [
        ('B', MatchKind.IDENTIFIER),
        ('A', MatchKind.NAME),
        ('C', MatchKind.NAME),
    ]
