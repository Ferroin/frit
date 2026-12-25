# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the choice of the archives that games are written to, shared by the frontends.'''

import sys

from typing import TYPE_CHECKING, cast
lazy import re

lazy from pathlib import Path, PurePosixPath
lazy from zipfile import ZipFile

import pytest

from frit.frontend._common.archive_output import CopyContainers
from tests.helpers import requires_native
lazy from frit.core.file.container import _torrentzip as torrentzip
lazy from frit.core.file.container.zip import Zip
lazy from frit.core.registry import CONTAINER_REGISTRY
lazy from frit.core.util import path_fingerprint
lazy from frit.frontend._common import archive_output
lazy from frit.frontend._common.archive_output import Packer, archive_aliases, archive_class, archive_format, glob_pattern, holds_files
lazy from frit.frontend._common.selection import GameKind, SelectedFile, SelectedGame, SourceRef

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping
    from typing import Any


@pytest.fixture
def without_native(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    '''Run a test as if frit.native.zip were not installed.'''
    monkeypatch.setitem(sys.modules, 'frit.native.zip', None)
    torrentzip._native.cache_clear()
    yield
    torrentzip._native.cache_clear()


def _zip(path: Path, *names: str, kind: str = 'zip') -> Path:
    '''Write a ZIP archive of the given type whose members hold their own names.'''
    source = path.with_name('plain')

    with ZipFile(source, 'w') as archive:
        for name in names:
            archive.writestr(name, '' if name.endswith('/') else name)

    Zip.create(Zip(source), path, {'type': kind})
    source.unlink()
    return path


def _files(*sources: tuple[Path, ...], part: str | None = None) -> tuple[SelectedFile, ...]:
    '''Return files that can be read from the given members of archives.'''
    return tuple(
        SelectedFile(name=paths[0].name, size=1, sources=tuple(
            SourceRef(path=path, format='raw', contained=True, part=part, fingerprints=((path.parent, path_fingerprint(path.parent)),))
            for path in paths
        ))
        for paths in sources
    )


def _names(*names: str | None) -> tuple[PurePosixPath | None, ...]:
    return tuple(None if name is None else PurePosixPath(name) for name in names)


def _packer(copy: CopyContainers = CopyContainers.VALID, kind: str = 'zip', **options: Any) -> Packer:
    return Packer(archive_format('zip', {'type': kind}), copy=copy, **options)


@requires_native('zip')
@pytest.mark.parametrize(('name', 'flags', 'kind'), (
    ('torrentzip', {}, 'torrentzip'),
    ('TorrentZip', {'type': 'torrentzip'}, 'torrentzip'),
    ('rvzstd', {}, 'rvzstd'),
    ('rvzstd', {'type': 'rvzstd'}, 'rvzstd'),
    ('zip', {}, 'torrentzip'),
    ('ZIP', {'type': 'zip'}, 'zip'),
))
def test_zip_names(name: str, flags: Mapping[str, str], kind: str) -> None:
    '''Each alias MUST stand for ZIP archives of its type, alone or with the same type, and `zip` alone for the default type.'''
    fmt = archive_format(name, flags)
    assert (fmt.id, fmt.flags, fmt.extension, fmt.cls) == ('zip', {'type': kind}, '.zip', Zip)


@requires_native('seven_zip')
def test_seven_zip() -> None:
    '''A format MUST be found by its aliases, and get its shortest extension and default flags.'''
    fmt = archive_format('7zip', {'level': 1})
    assert (fmt.id, fmt.extension, fmt.flags['level'], fmt.flags['solid']) == ('7z', '.7z', 1, True)


def test_extension_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The extension MUST be looked up once, so that worker processes use the same one, and do not repeat warnings.'''
    registration = CONTAINER_REGISTRY._find(CONTAINER_REGISTRY['zip'])
    monkeypatch.setattr(registration, 'preferred_extension', '.other')
    fmt = archive_format('zip', {'type': 'zip'})
    monkeypatch.setattr(registration, 'preferred_extension', None)
    assert fmt.extension == '.other'


@pytest.mark.parametrize(('name', 'flags', 'message'), (
    ('torrentzip', {'type': 'zip'}, 'torrentzip cannot be combined with the flag type=zip'),
    ('rvzstd', {'type': 'torrentzip'}, 'rvzstd cannot be combined with the flag type=torrentzip'),
    ('zip', {'type': 'other'}, 'must be one of'),
    ('zip', {'level': 1}, "Unknown flag 'level'"),
    ('gzip', {}, 'gzip is not an archive format'),
    ('rar', {}, 'rar is not an archive format'),
    ('no-such', {}, "Unknown container format: 'no-such'"),
))
def test_bad_formats(name: str, flags: Mapping[str, str | int], message: str) -> None:
    '''Formats that cannot hold several files, and flags that do not fit, MUST be refused.'''
    with pytest.raises(ValueError, match=message):
        archive_format(name, flags)


@pytest.mark.usefixtures('without_native')
def test_formats_without_native() -> None:
    '''Without frit.native.zip, `zip` MUST stand for ordinary ZIP archives, and the aliases MUST be errors.'''
    assert archive_format('zip', {}).flags == {'type': 'zip'}
    assert archive_class('torrentzip') is Zip

    for name in ('torrentzip', 'rvzstd'):
        with pytest.raises(ValueError, match='requires the frit-native-zip package'):
            archive_format(name, {})


@pytest.mark.parametrize('name', ('torrentzip', 'rvzstd', 'zip'))
def test_formats_without_zip(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If the ZIP format is not available, as its plugin can be disabled, its aliases MUST be as unknown as the format.'''
    class Registry(dict[str, type[Zip]]):
        aliases: Mapping[str, str] = {}

    assert archive_aliases() == ('rvzstd', 'torrentzip')
    monkeypatch.setattr(archive_output, 'CONTAINER_REGISTRY', Registry())
    assert archive_aliases() == ()
    with pytest.raises(ValueError, match=f"Unknown container format: '{name}'"):
        archive_format(name, {})


@pytest.mark.parametrize(('glob', 'name', 'matches'), (
    ('*.chd', 'Game.CHD', True),
    ('*.chd', 'folder/Game.chd', True),
    ('*.chd', 'Game.chd.bin', False),
    ('Game?.[ab]', 'game1.b', True),
    ('Game', 'Game.bin', False),
))
def test_glob_pattern(glob: str, name: str, matches: bool) -> None:
    '''A glob MUST match whole names, including their folders, ignoring case.'''
    assert (glob_pattern(glob).search(name) is not None) is matches


@pytest.mark.parametrize(('members', 'expected'), (
    (('a', 'b/c'), True),
    (('b/c', 'b/', 'a'), True),
    (('a',), False),
    (('a', 'b/c', 'd'), False),
    (('a', 'B/c'), False),
    (('a', 'b/c', 'a'), False),
    (('a', 'b/c', 'empty/'), False),
))
def test_holds_files(members: tuple[str, ...], expected: bool) -> None:
    '''An archive MUST hold exactly the given files, and no folder without any of them.'''
    assert holds_files(members, {'a', 'b/c'}) is expected


@pytest.mark.parametrize(('exclude', 'expected'), (
    ((), True),
    (('*.iso',), True),
    # The names of MAME disks count as well, although these are never packed.
    (('*.iso', '*.chd'), False),
    (('rom.*',), False),
))
def test_packs(exclude: tuple[str, ...], expected: bool) -> None:
    '''A game MUST be packed unless the name of any of its files is excluded.'''
    packer = _packer(exclude=map(glob_pattern, exclude))
    source = (SourceRef(path=Path('x'), format='raw'),)
    rom, disk = SelectedFile(name='rom.1', size=1, sources=source), SelectedFile(name='disk', size=1, sources=source, disk=True)

    assert packer.packs(SelectedGame(group='DAT', name='Game', kind=GameKind.ITEMS, files=(rom, disk))) is expected
    assert not packer.packs(SelectedGame(group='DAT', name='Game', kind=GameKind.ITEMS, files=(disk,)))


def test_packs_regex() -> None:
    '''Regular expressions MUST match anywhere in a name.'''
    game = SelectedGame(group='DAT', name='Game', kind=GameKind.ITEMS, files=_files((Path('abc'),)))
    assert not _packer(exclude=(re.compile('b'),)).packs(game)
    assert _packer(exclude=(re.compile('^b'),)).packs(game)


@requires_native('zip')
@pytest.mark.parametrize(('stored', 'wanted', 'expected'), (
    ('zip', 'zip', {CopyContainers.ALWAYS, CopyContainers.VALID}),
    ('torrentzip', 'zip', {CopyContainers.ALWAYS, CopyContainers.VALID}),
    ('torrentzip', 'torrentzip', {CopyContainers.ALWAYS, CopyContainers.VALID}),
    ('zip', 'torrentzip', {CopyContainers.ALWAYS}),
    ('rvzstd', 'torrentzip', {CopyContainers.ALWAYS}),
    ('torrentzip', 'rvzstd', {CopyContainers.ALWAYS}),
))
def test_copy_modes(stored: str, wanted: str, expected: set[CopyContainers], tmp_path: Path) -> None:
    '''Each mode MUST only allow the types of ZIP archive that it says.'''
    archive = _zip(tmp_path / 'a.zip', 'a', 'b', kind=stored)
    files = _files((archive / 'a',), (archive / 'b',))
    found = {mode: _packer(mode, wanted).find_copy(files, _names('a', 'b')) for mode in CopyContainers}

    assert {mode for mode, source in found.items() if source is not None} == expected
    copy = found[CopyContainers.ALWAYS]
    assert copy is not None
    assert (copy.path, copy.part, copy.contained, copy.fingerprints) == (archive, None, False, ((archive, path_fingerprint(archive)),))


@pytest.mark.parametrize(('members', 'names'), (
    (('a', 'b', 'readme'), ('a', 'b')),
    (('a', 'b'), ('a', 'c')),
    (('x/a', 'x/b'), ('a', 'b')),
    (('a', 'b', 'empty/'), ('a', 'b')),
))
def test_other_contents(members: tuple[str, ...], names: tuple[str, ...], tmp_path: Path) -> None:
    '''An archive with another member, or a member with another name, MUST NOT be copied in any mode.'''
    archive = _zip(tmp_path / 'a.zip', *members)
    files = _files((archive / members[0],), (archive / members[1],))

    for mode in CopyContainers:
        assert _packer(mode).find_copy(files, _names(*names)) is None


def test_nothing_packed() -> None:
    '''There MUST NOT be an archive to copy for a game without any file to pack.'''
    assert _packer().find_copy(_files((Path('disk'),)), _names(None)) is None


def test_changed_data(tmp_path: Path) -> None:
    '''An archive whose data is patched or decompressed first MUST NOT be copied.'''
    archive = _zip(tmp_path / 'a.zip', 'a')
    assert _packer().find_copy(_files((archive / 'a',)), _names('a')) is not None
    assert _packer().find_copy(_files((archive / 'a',), part='patched'), _names('a')) is None


def test_several_archives(tmp_path: Path) -> None:
    '''All files MUST come from the same archive, the lowest path MUST be used, and disks MUST be ignored.'''
    first, second, third = (_zip(tmp_path / f'{name}.zip', 'a', 'x/b') for name in '123')
    files = _files((third / 'a', first / 'a', second / 'a'), (third / 'x' / 'b', second / 'x' / 'b'), (Path('disk'),))
    names = _names('a', 'x/b', None)
    copy = _packer().find_copy(files, names)

    assert copy is not None and copy.path == second
    copy = _packer().find_copy(files, names, preferred=True)
    assert copy is not None and copy.path == third
    assert _packer().find_copy(_files((first / 'a',), (second / 'x' / 'b',)), _names('a', 'x/b')) is None


@pytest.mark.parametrize('kind', ('missing', 'format', 'damaged', 'excluded'))
def test_unusable_archives(kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A path that is not an archive in the right format, or cannot be read, MUST NOT be copied.'''
    archive = tmp_path / 'a.zip'

    if kind == 'format':
        archive.write_bytes(b'not a ZIP archive')
    elif kind != 'missing':
        _zip(archive, 'a')

    def damaged(*_: object) -> bool:
        raise EOFError

    if kind == 'damaged':
        monkeypatch.setattr(Zip, 'is_valid_output', damaged)

    packer = _packer(skip_container_formats=('zip',) if kind == 'excluded' else ())
    assert packer.find_copy(_files((archive / 'a',)), _names('a')) is None


def test_split_archive(tmp_path: Path) -> None:
    '''An archive that is split into several files MUST NOT be copied, as only one of them would be.'''
    data = _zip(tmp_path / 'whole.zip', 'a').read_bytes()
    first = tmp_path / 'a.zip.001'
    first.write_bytes(data[:40])
    (tmp_path / 'a.zip.002').write_bytes(data[40:])

    assert Zip(first).members == ('a',)
    assert _packer(CopyContainers.ALWAYS).find_copy(_files((first / 'a',)), _names('a')) is None


def test_archives_are_read_once(tmp_path: Path) -> None:
    '''An archive MUST only be examined once in a run, and it MUST be possible to stop the run before that.'''
    archive = _zip(tmp_path / 'a.zip', 'a')
    checks: list[None] = []
    packer = _packer(check=lambda: checks.append(None))

    for _ in range(2):
        assert packer.find_copy(_files((archive / 'a',)), _names('a')) is not None
    assert len(checks) == 1

    def stop() -> None:
        raise InterruptedError

    with pytest.raises(InterruptedError):
        _packer(check=cast('Any', stop)).find_copy(_files((archive / 'a',)), _names('a'))
