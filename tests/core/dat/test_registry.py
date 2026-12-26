# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.registry, using the test database format from conftest.py.'''

from typing import TYPE_CHECKING, Any, cast
lazy import warnings

lazy from pathlib import Path
lazy from zipfile import ZipFile

import pytest
lazy import py7zr

from frit.core.dat import collection
from frit.core.dat.registry import DATABASE_REGISTRY, MINIMUM_MATCH, DatabaseRegistry
lazy from frit.core.dat import base
lazy from frit.core.file.container.seven_zip import SevenZip
lazy from frit.core.file.node import Archive, get_node
lazy from frit.core.plugin import PLUGIN_MANAGER, PluginKind
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from frit.core.dat.base import FileDatabase


def test_global_registry() -> None:
    '''The global registry MUST be a DatabaseRegistry, and only content matches MUST be loaded.'''
    assert isinstance(DATABASE_REGISTRY, DatabaseRegistry)
    assert MINIMUM_MATCH is FormatMatch.STRUCTURE_MATCH


def test_global_registry_plugins() -> None:
    '''The global registry MUST load DAT plugins from PLUGIN_MANAGER by default.'''
    assert DATABASE_REGISTRY.plugin_kind is PluginKind.DAT
    assert DATABASE_REGISTRY.plugin_manager is PLUGIN_MANAGER


def test_best_format(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Files MUST only be assigned a format that matches their content.'''
    good = tmp_path / 'db.txt'
    good.write_text('FRITTESTDB\n')
    bad = tmp_path / 'bad.testdb'
    bad.write_text('nothing\n')
    registry = collection.DATABASE_REGISTRY

    assert registry.best_format(good) is test_format
    assert registry.best_format(bad) is None
    assert registry.best_format(good, skip_formats=('frit-test-db',)) is None

    archive = tmp_path / 'dbs.zip'

    with ZipFile(archive, 'w') as output:
        output.writestr('db.testdb', 'FRITTESTDB\n')

    assert registry.best_format(archive) is None


@pytest.mark.parametrize('reverse', (False, True))
def test_best_format_tie(test_format: type[FileDatabase], reverse: bool, tmp_path: Path) -> None:
    '''Formats matching equally well at the same priority MUST be resolved by canonical ID, not registration order.'''
    first, second = (
        cast('type[FileDatabase]', type(
            f'_{suffix.upper()}', (test_format,), {'__slots__': ()},
            name=f'frit test database {suffix}', id=f'frit-test-db-{suffix}', file_extensions=frozenset({'.testdb'}),
        ))
        for suffix in ('a', 'b')
    )

    path = tmp_path / 'db.testdb'
    path.write_text('FRITTESTDB\n')
    registry = DatabaseRegistry()

    for fmt in (second, first) if reverse else (first, second):
        registry.register(fmt)

    assert {f for f, _ in registry.detect_format(path)} == {first, second}
    assert registry.best_format(path) is first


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
    assert collection.DATABASE_REGISTRY.scan_archive(node) == (('b/second.testdb', test_format), ('first.dat', test_format))


@pytest.mark.parametrize('names', (('x:a.testdb', 'dir/x:b.testdb'), ('x:a.testdb', 'x:a.testdb')))
def test_scan_archive_drive_letters(names: tuple[str, ...], test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Databases with names that look like they start with a drive letter MUST be found in archives.'''
    archive = tmp_path / 'dbs.zip'

    with ZipFile(archive, 'w') as output, warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)
        for name in names:
            output.writestr(name, 'FRITTESTDB\n')

    node = get_node(archive)
    assert isinstance(node, Archive)
    assert collection.DATABASE_REGISTRY.scan_archive(node) == tuple((name, test_format) for name in names)
    found = collection.DatabaseCollection.scan(archive)
    assert not found.errors
    assert {cast('Any', database).path for database in found} == {Path(f'{archive}/{name}') for name in names}


@pytest.mark.parametrize(('members', 'expected'), (
    ((('first.testdb', True), ('/first.testdb', False)), ('first.testdb',)),
    ((('./first.testdb', False), ('../first.testdb', True), ('first.testdb', True)), ('first.testdb',)),
    ((('first.testdb', False), ('/first.testdb', True)), ()),
    ((('/first.testdb', True), ('../first.testdb', False)), ('/first.testdb',)),
    ((('./first.testdb', True),), ('./first.testdb',)),
))
def test_scan_archive_same_path(
    members: tuple[tuple[str, bool], ...], expected: tuple[str, ...], test_format: type[FileDatabase], tmp_path: Path,
) -> None:
    '''Only the member that the path of several members refers to MUST be reported and loaded.'''
    archive = tmp_path / 'dbs.zip'

    with ZipFile(archive, 'w') as output:
        for name, valid in members:
            output.writestr(name, 'FRITTESTDB\n' if valid else 'not a database\n')

    node = get_node(archive)
    assert isinstance(node, Archive)
    assert collection.DATABASE_REGISTRY.scan_archive(node) == tuple((name, test_format) for name in expected)
    found = collection.DatabaseCollection.scan(archive)
    assert not found.errors
    assert [cast('Any', database).path for database in found] == [archive / 'first.testdb'] * len(expected)


def test_scan_archive_member_without_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The archive itself MUST NOT be checked for members that no path refers to.'''
    from unittest.mock import Mock

    archive = tmp_path / 'dbs.zip'
    with ZipFile(archive, 'w') as output:
        for name in ('..', '/.', '.', 'readme.txt'):
            output.writestr(name, 'not a database\n')

    check = Mock(return_value=None)
    monkeypatch.setattr(DatabaseRegistry, 'best_format', check)
    node = get_node(archive)
    assert isinstance(node, Archive)
    assert not DatabaseRegistry().scan_archive(node)
    check.assert_called_once_with(archive / 'readme.txt')


def test_dat_probes_share_prefix(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Base DAT probes MUST share one read and receive only their declared prefix size.'''
    from unittest.mock import Mock

    def probe(cls: type[FileDatabase], head: bytes) -> bool:
        return head == b'FRITTESTDB\nX'

    short_probe = cast('type[FileDatabase]', type(
        '_ShortProbe', (test_format,), {'__slots__': (), 'PROBE_SIZE': 12, '_probe': classmethod(probe)},
        name='Short test DAT probe', id='short-test-probe', file_extensions=frozenset({'.testdb'}),
    ))

    path = tmp_path / 'db.testdb'
    path.write_bytes(b'FRITTESTDB\nX' + b'Y' * 4096)
    registry = DatabaseRegistry()
    registry.register(short_probe)
    registry.register(test_format)
    read = Mock(wraps=base._read_probe_prefix)
    monkeypatch.setattr(base, '_read_probe_prefix', read)
    matches = dict(registry.detect_format(path, return_all=True))
    assert matches[short_probe] > FormatMatch.EXTENSION_MATCH
    assert matches[test_format] > FormatMatch.EXTENSION_MATCH
    read.assert_called_once()


def test_scan_solid_archive(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A cold solid-archive scan MUST batch member reads and preserve the listed order.'''
    from unittest.mock import Mock

    path = tmp_path / 'databases.7z'
    with py7zr.SevenZipFile(path, 'w') as archive:
        archive.writestr(b'FRITTESTDB\n', 'b.testdb')
        archive.writestr(b'Not a database', 'readme.txt')
        archive.writestr(b'FRITTESTDB\n', 'a.testdb')

    node = get_node(path)
    assert isinstance(node, SevenZip)
    read = Mock(side_effect=AssertionError('a member was opened individually'))
    monkeypatch.setattr(base, '_read_probe_prefix', read)
    registry = DatabaseRegistry()
    registry.register(test_format)
    expected = (('b.testdb', test_format), ('a.testdb', test_format))
    assert registry.scan_archive(node) == expected
    read.assert_not_called()
