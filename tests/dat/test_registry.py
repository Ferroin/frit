# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.dat.registry, using the test database format from conftest.py.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.node',
    'frit.core.types.format',
    'frit.dat.base',
    'frit.dat.registry',
    'typing',
    'zipfile',
)

from typing import TYPE_CHECKING
from zipfile import ZipFile

from frit.core.file.node import Archive, get_node
from frit.core.types.format import FormatMatch
from frit.dat import base
from frit.dat.registry import DATABASE_REGISTRY, MINIMUM_MATCH, DatabaseRegistry

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.dat.base import FileDatabase


def test_global_registry() -> None:
    '''The global registry MUST be a DatabaseRegistry, and only content matches MUST be loaded.'''
    assert isinstance(DATABASE_REGISTRY, DatabaseRegistry)
    assert MINIMUM_MATCH is FormatMatch.STRUCTURE_MATCH


def test_best_format(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Files MUST only be assigned a format that matches their content.'''
    good = tmp_path / 'db.txt'
    good.write_text('FRITTESTDB\n')
    bad = tmp_path / 'bad.testdb'
    bad.write_text('nothing\n')
    registry = base.DATABASE_REGISTRY

    assert registry.best_format(good) is test_format
    assert registry.best_format(bad) is None
    assert registry.best_format(good, skip_formats=('frit-test-db',)) is None

    archive = tmp_path / 'dbs.zip'

    with ZipFile(archive, 'w') as output:
        output.writestr('db.testdb', 'FRITTESTDB\n')

    assert registry.best_format(archive) is None


def test_scan_archive(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Every member of an archive holding a database MUST be found, in archive order.'''
    archive = tmp_path / 'dbs.zip'

    with ZipFile(archive, 'w') as output:
        output.writestr('b/second.testdb', 'FRITTESTDB\n')
        output.writestr('readme.txt', 'not a database\n')
        output.writestr('a/', '')
        output.writestr('first.dat', 'FRITTESTDB\n')

    node = get_node(archive)
    assert isinstance(node, Archive)
    assert base.DATABASE_REGISTRY.scan_archive(node) == (('b/second.testdb', test_format), ('first.dat', test_format))
