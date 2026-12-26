# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for node locking and archive paths.'''

from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Final, cast
lazy import errno
lazy import gzip
lazy import os
lazy import subprocess
lazy import sys

lazy from concurrent.futures import ThreadPoolExecutor
lazy from functools import partial
lazy from io import BytesIO
lazy from pathlib import Path
lazy from shutil import copyfile
lazy from threading import Event, Thread
lazy from zipfile import ZipFile

import pytest

from frit.core.file.container.zip import Zip
from frit.core.file.container.zstd import Zstd
from tests.helpers import load_seven_zip_fallback, requires_native
lazy import frit.core.file.node as node_module

lazy from frit.core.file import open_file
lazy from frit.core.file.node import (
    Archive,
    ArchiveMemberDirectory,
    ArchiveMemberFile,
    CompressedFile,
    CreateFlag,
    Directory,
    File,
    FileBase,
    Node,
    WritableArchive,
    _node_lock,
    get_node,
    has_member_path,
    join_archive_member,
    join_sibling,
    observe_creation,
)
lazy from frit.core.registry import CONTAINER_REGISTRY
lazy from frit.core.types.exceptions import InvalidPath
lazy from frit.core.types.format import FormatMatch, LiteAutodetectionRegistry
lazy from frit.core.util import note_read_errors
lazy from tests.helpers import require_symlinks

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from frit.core.file.node import Container, CreateFlagValue
    from frit.core.types.file import WRBinary


def test_node_lock_exception(tmp_path: Path) -> None:
    '''An exception MUST release the key for the next operation.'''
    with pytest.raises(ValueError):
        with _node_lock(tmp_path):
            raise ValueError('failure')
    with _node_lock(tmp_path):
        pass


def test_node_lock_contention(tmp_path: Path) -> None:
    '''A waiting thread MUST acquire the key after exceptional release.'''
    waiting = Event()

    def acquire() -> None:
        waiting.set()
        with _node_lock(tmp_path):
            pass

    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(ValueError):
            with _node_lock(tmp_path):
                future = pool.submit(acquire)
                assert waiting.wait(5)
                assert not future.done()
                with _node_lock(tmp_path / 'other'):
                    pass
                raise ValueError('failure')
        future.result(timeout=5)


def test_archive_member_component_matching(tmp_path: Path) -> None:
    '''Prefix collisions MUST NOT hide files or invent directories.'''
    path = tmp_path / 'members.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('foo', b'first')
        archive.writestr('foobar', b'second')
        archive.writestr('dir/child', b'nested')
        archive.writestr('empty/', b'')
    get_node(path, Zip)
    member = get_node(path / 'foo')
    assert isinstance(member, ArchiveMemberFile)
    with member.open('r') as source:
        assert source.read() == b'first'
    assert isinstance(get_node(path / 'dir'), ArchiveMemberDirectory)
    assert isinstance(get_node(path / 'empty'), ArchiveMemberDirectory)
    for missing in ('fo', 'di', 'missing'):
        with pytest.raises(ValueError, match='does not exist within archive'):
            get_node(path / missing)


def test_archive_children(tmp_path: Path) -> None:
    '''Enumeration MUST include each direct file and implicit or explicit directory once.'''
    path = tmp_path / 'tree.zip'
    with ZipFile(path, 'w') as archive:
        for name in ('root', 'dir/a', 'dir/deep/b', 'dir/deep/c', 'empty/'):
            archive.writestr(name, b'contents')
    node = get_node(path, Zip)
    assert tuple(child.name for child in node.children) == ('root', 'dir', 'empty')
    directory = get_node(path / 'dir', ArchiveMemberDirectory)
    assert tuple(child.name for child in directory.children) == ('a', 'deep')
    deep = get_node(path / 'dir' / 'deep', ArchiveMemberDirectory)
    assert tuple(child.name for child in deep.children) == ('b', 'c')
    assert not get_node(path / 'empty', ArchiveMemberDirectory).children


def test_empty_archive_children(tmp_path: Path) -> None:
    '''Empty archives MUST enumerate no children.'''
    path = tmp_path / 'empty.zip'
    with ZipFile(path, 'w'):
        pass
    assert not Zip(path).children


def test_archive_member_drive_letters(tmp_path: Path) -> None:
    '''Members with names that look like they start with a drive letter MUST be found within the archive.'''
    path = tmp_path / 'drives.zip'
    names = ('x:y.v64', 'x:/deep/z:a', 'dir/x:b')

    with ZipFile(path, 'w') as archive:
        for name in names:
            archive.writestr(name, name.encode())

    for name in names:
        member = get_node(join_archive_member(path, name))
        assert isinstance(member, ArchiveMemberFile)
        assert member.member_path == name
        assert member.path == Path(f'{path}/{name}')
        assert open_file(member.path).file.read() == name.encode()

    node = get_node(path, Zip)
    assert tuple(child.path for child in node.children) == tuple(Path(f'{path}/{name}') for name in ('x:y.v64', 'x:', 'dir'))
    directory = get_node(join_archive_member(path, 'x:'), ArchiveMemberDirectory)
    assert tuple(child.name for child in directory.children) == ('deep',)
    assert isinstance(get_node(join_archive_member(path, 'x:/deep')), ArchiveMemberDirectory)

    with pytest.raises(ValueError, match='does not exist within archive'):
        get_node(join_archive_member(path, 'x:missing'))


def test_archive_member_rooted(tmp_path: Path) -> None:
    '''Members with names that start with a slash MUST be read from the archive, and never from the host.'''
    host = tmp_path / 'host.bin'
    host.write_bytes(b'host')
    path = tmp_path / 'rooted.zip'
    absolute = f'/{host.as_posix().lstrip("/")}'
    names = (absolute, '//server/share/a', '/dir/b', '/both', 'both', '/empty/')

    with ZipFile(path, 'w') as archive:
        for name in names:
            archive.writestr(name, name.encode())

    for name in (absolute, '//server/share/a', '/dir/b', 'both'):
        member = get_node(join_archive_member(path, name))
        assert isinstance(member, ArchiveMemberFile)
        assert member.path.is_relative_to(path)
        assert member.member_path == name
        assert open_file(member.path).file.read() == name.encode()

    assert join_archive_member(path, '/both') == path / 'both'
    node = get_node(path, Zip)
    assert [child.name for child in node.children][1:] == ['server', 'dir', 'both', 'empty']
    assert [child.path for child in get_node(path / 'dir', ArchiveMemberDirectory).children] == [path / 'dir' / 'b']
    assert not get_node(path / 'empty', ArchiveMemberDirectory).children

    with pytest.raises(ValueError, match='does not exist within archive'):
        get_node(path / 'missing')


def test_archive_member_parent_components(tmp_path: Path) -> None:
    '''Members with names that have `..` components MUST be read from the archive, and their paths MUST NOT lead out of it.'''
    (tmp_path / 'host.bin').write_bytes(b'host')
    path = tmp_path / 'parents.zip'
    paths = {'../host.bin': 'host.bin', '/../../a': 'a', 'dir/../b': 'dir/b', '../x:/c': 'x:/c', 'both': 'both'}

    with ZipFile(path, 'w') as archive:
        for name in (*paths, '../both', '../empty/', '..'):
            archive.writestr(name, name.encode())

    for name, expected in paths.items():
        member = get_node(join_archive_member(path, name))
        assert isinstance(member, ArchiveMemberFile)
        assert member.path == Path(f'{path}/{expected}')
        assert member.member_path == name
        assert open_file(member.path).file.read() == name.encode()

    assert join_archive_member(path, '../both') == path / 'both'
    assert join_archive_member(path, '..') == path
    node = get_node(path, Zip)
    assert node.member_name(path) == ''
    assert [child.name for child in node.children] == ['host.bin', 'a', 'dir', 'x:', 'both', 'empty']


def test_archive_member_redundant_components(tmp_path: Path) -> None:
    '''Members with names that have empty or `.` components MUST be files that are read by their path.'''
    path = tmp_path / 'redundant.zip'
    paths = {'./a': 'a', 'dir//b': 'dir/b', 'dir/./c': 'dir/c', './/d': 'd', 'e/.': 'e', '.f': '.f', 'both': 'both'}

    with ZipFile(path, 'w') as archive:
        for name in ('./both', *paths, './empty/'):
            archive.writestr(name, name.encode())

    for name, expected in paths.items():
        member = get_node(join_archive_member(path, name))
        assert isinstance(member, ArchiveMemberFile)
        assert member.path == path / expected
        assert member.member_path == name
        assert open_file(member.path).file.read() == name.encode()

    assert isinstance(get_node(path / 'dir'), ArchiveMemberDirectory)
    assert isinstance(get_node(path / 'empty'), ArchiveMemberDirectory)


@pytest.mark.parametrize(('name', 'expected'), (
    ('', False), ('.', False), ('..', False), ('/.', False), ('../..', False), ('./../', False),
    ('a', True), ('a.', True), ('...', True), ('dir/..', True), ('../a/', True), ('/..a', True),
))
def test_has_member_path(name: str, expected: bool, tmp_path: Path) -> None:
    assert has_member_path(name) is expected
    assert (join_archive_member(tmp_path, name) != tmp_path) is expected


def test_join_sibling(tmp_path: Path) -> None:
    '''Names that look like they start with a drive letter MUST only be kept as they are within archives.'''
    path = tmp_path / 'set.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr('dir/a', b'')

    for directory in (path, path / 'dir'):
        assert join_sibling(directory, 'x:y') == Path(f'{directory}/x:y')

    for name in ('x:y', os.path.abspath(tmp_path / 'c')):
        assert join_sibling(tmp_path, name) == tmp_path / name

    assert join_sibling(path, 'x:y', ('zip',)) == path / 'x:y'


def test_join_sibling_archive_confined(tmp_path: Path) -> None:
    '''References within an archive MUST only lead to members, unlike those of files that are not in one.'''
    path = tmp_path / 'set.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr('a/x:/c', b'')

    nested = join_archive_member(path, 'a/x:')

    for directory, name, expected in (
        (path, '../b', 'b'), (path / 'a', '../b/c', 'b/c'), (path / 'a', '../../../b', 'b'), (path / 'a', 'b/../c', 'a/c'),
        (path / 'a', '../x:/../c', 'c'), (nested, '../b', 'a/b'), (nested, 'y:b', 'a/x:/y:b'), (path / 'a', '..', ''),
    ):
        assert join_sibling(directory, name) == Path(f'{path}/{expected}')

    for name in ('/b', '//b/c/d', os.path.abspath(tmp_path / 'b')):
        for directory in (path, path / 'a', nested):
            with pytest.raises(InvalidPath, match='absolute path'):
                join_sibling(directory, name)

        assert join_sibling(tmp_path, name) == tmp_path / name

    assert join_sibling(tmp_path, '../b') == tmp_path / '..' / 'b'
    assert join_sibling(path, '../b', ('zip',)) == path / '..' / 'b'


@pytest.mark.parametrize('portable', (False, True))
@pytest.mark.parametrize('link_kind', ('file', 'directory', 'root', 'dangling'))
def test_extract_rejects_links(portable: bool, link_kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Existing links MUST NOT redirect extraction outside its destination.'''
    if portable:
        monkeypatch.setattr(os, 'supports_dir_fd', set())
    outside = tmp_path / 'outside'
    outside.mkdir()
    victim = outside / 'file'
    victim.write_bytes(b'preserve')
    target = tmp_path / 'target'
    require_symlinks(tmp_path)
    if link_kind == 'root':
        target.symlink_to(outside, target_is_directory=True)
    else:
        target.mkdir()
        if link_kind == 'directory':
            (target / 'dir').symlink_to(outside, target_is_directory=True)
        else:
            (target / 'file').symlink_to(victim if link_kind == 'file' else outside / 'missing')
    path = tmp_path / 'links.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('dir/file' if link_kind == 'directory' else 'file', b'replacement')
    with pytest.raises((OSError, ValueError)):
        Zip(path).extract_all(target)
    assert victim.read_bytes() == b'preserve'
    assert not (outside / 'missing').exists()


@pytest.mark.parametrize('portable', (False, True))
def test_extract_directories(portable: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Extraction MUST support nested and explicit directories without overwriting files.'''
    if portable:
        monkeypatch.setattr(os, 'supports_dir_fd', set())
    path = tmp_path / 'tree.zip'
    with ZipFile(path, 'w') as archive:
        for name, data in (('dir/', b''), ('dir/one', b'1'), ('dir/two', b'2'), ('empty/', b'')):
            archive.writestr(name, data)
    target = tmp_path / 'target'
    Zip(path).extract_all(Node(target))
    assert (target / 'dir' / 'one').read_bytes() == b'1'
    assert (target / 'dir' / 'two').read_bytes() == b'2'
    assert (target / 'empty').is_dir()
    with pytest.raises(FileExistsError):
        Zip(path).extract_all(target)
    assert (target / 'dir' / 'one').read_bytes() == b'1'


@pytest.mark.parametrize('portable', (False, True))
def test_extract_empty_destination(portable: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Sanitizing a member to an empty path MUST fail rather than open the root.'''
    if portable:
        monkeypatch.setattr(os, 'supports_dir_fd', set())
    path = tmp_path / 'invalid.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('../', b'')
    with pytest.raises(ValueError, match='empty destination'):
        Zip(path).extract_all(tmp_path / 'target')


@pytest.mark.parametrize('collision', ('archive', 'destination'))
def test_extract_preflights_late_conflict(collision: str, tmp_path: Path) -> None:
    '''Path conflicts MUST be detected before any archive member is written.'''
    source = tmp_path / 'conflict.zip'
    target = tmp_path / 'target'
    target.mkdir()
    with ZipFile(source, 'w') as archive:
        archive.writestr('nested/first', b'first')
        archive.writestr('second', b'second')
        if collision == 'archive':
            archive.writestr('./second', b'duplicate')
        else:
            (target / 'second').write_bytes(b'existing')
    with pytest.raises(FileExistsError):
        Zip(source).extract_all(target)
    assert not (target / 'nested').exists()
    if collision == 'destination':
        assert (target / 'second').read_bytes() == b'existing'


@pytest.mark.parametrize('portable', (False, True))
def test_extract_discards_failed_member(portable: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failed member MUST leave neither a partial output nor a staging file.'''
    if portable:
        monkeypatch.setattr(os, 'supports_dir_fd', set())
    source = tmp_path / 'tree.zip'
    target = tmp_path / 'target'
    with ZipFile(source, 'w') as archive:
        archive.writestr('first', b'data')
        archive.writestr('second', b'data')

    def extract_member(self: Zip, member: str, output: WRBinary) -> None:
        assert not (target / member).exists()
        output.write(b'data')
        if member == 'second':
            raise OSError('write failed')

    monkeypatch.setattr(Zip, 'extract_member', extract_member)
    with pytest.raises(OSError, match='write failed'):
        Zip(source).extract_all(target)
    assert list(target.iterdir()) == [target / 'first']
    assert (target / 'first').read_bytes() == b'data'


def test_get_node_reentrant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A nested lookup of the same path from within get_node() MUST NOT deadlock.'''
    path = tmp_path / 'nested.bin'
    path.write_bytes(b'data')
    entered = Event()
    nested: list[Node] = []

    class Registry:
        __slots__ = ()

        @staticmethod
        def detect_format(target: Path, skip_formats: frozenset[str] = frozenset()) -> tuple[()]:
            if not entered.is_set():
                entered.set()
                nested.append(get_node(target))

            return ()

    monkeypatch.setattr(node_module, 'CONTAINER_REGISTRY', Registry())
    result: list[Node] = []
    thread = Thread(target=lambda: result.append(get_node(path)), daemon=True)
    thread.start()
    thread.join(5)
    assert not thread.is_alive()
    assert len(nested) == 1
    assert get_node(path) is result[0]


class _AlternateZip(
    Zip, name='Alternate ZIP', id='zip-alternate', file_extensions=frozenset({'.zip'}), priority=Zip.META.priority,
):
    __slots__ = ()


@pytest.mark.parametrize('reverse', (False, True))
def test_get_node_tied_container_formats(reverse: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Equal-priority container matches MUST expose the same node type regardless of registration order.'''
    registry: LiteAutodetectionRegistry[Container] = LiteAutodetectionRegistry()
    for fmt in (_AlternateZip, Zip) if reverse else (Zip, _AlternateZip):
        registry.register(fmt)
    monkeypatch.setattr(node_module, 'CONTAINER_REGISTRY', registry)

    path = tmp_path / 'tied.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('member.bin', b'')
    assert {fmt for fmt, _ in registry.detect_format(path)} == {Zip, _AlternateZip}
    assert type(get_node(path)) is Zip


def test_get_node_unchanged(tmp_path: Path) -> None:
    '''Repeated lookups of an unchanged path MUST return the cached node.'''
    path = tmp_path / 'same.bin'
    path.write_bytes(b'data')
    assert get_node(path) is get_node(path)


def test_get_node_created(tmp_path: Path) -> None:
    '''A path looked up before it existed MUST resolve to its real node type once created.'''
    path = tmp_path / 'later.bin'
    assert type(get_node(path)) is Node
    path.write_bytes(b'data')
    assert isinstance(get_node(path, File), File)
    assert isinstance(get_node(path), File)


def test_get_node_replaced(tmp_path: Path) -> None:
    '''Replacing a file with a directory MUST change the node type.'''
    path = tmp_path / 'entry'
    path.write_bytes(b'data')
    assert isinstance(get_node(path), File)
    path.unlink()
    path.mkdir()
    assert isinstance(get_node(path), Directory)


def test_get_node_archive_rewritten(tmp_path: Path) -> None:
    '''Rewriting an archive MUST refresh both the archive node and its member nodes.'''
    path = tmp_path / 'changing.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr('a', b'first')

    node = get_node(path)
    assert isinstance(node, Archive)
    assert tuple(node.members) == ('a',)

    with get_node(path / 'a', ArchiveMemberFile).open('r') as member:
        assert member.read() == b'first'

    path.unlink()

    with ZipFile(path, 'w') as archive:
        archive.writestr('a', b'second version')
        archive.writestr('b', b'added')

    node = get_node(path)
    assert isinstance(node, Archive)
    assert sorted(node.members) == ['a', 'b']

    with get_node(path / 'a', ArchiveMemberFile).open('r') as member:
        assert member.read() == b'second version'

    assert isinstance(get_node(path / 'b'), ArchiveMemberFile)


def test_get_node_wrong_type(tmp_path: Path) -> None:
    '''Requesting a different node type for an unchanged cached path MUST raise ValueError.'''
    path = tmp_path / 'typed.bin'
    path.write_bytes(b'data')
    assert isinstance(get_node(path), File)

    with pytest.raises(ValueError, match='Invalid node type'):
        get_node(path, Directory)


ARCHIVE_BACKENDS: Final = (
    ('Zip', 'case1.zip'),
    ('SevenZip', 'case1.7z'),
)


def archive_backend(name: str) -> type[Archive]:
    '''Return the pooled archive backend class named `name`.'''
    return Zip if name == 'Zip' else cast(type[Archive], load_seven_zip_fallback().SevenZip)


def fill_handle_pool(path: Path) -> None:
    '''Evict every pooled archive handle by opening enough new ones.'''
    for _ in range(node_module.ARCHIVE_HANDLE_LIMIT):
        Zip(path)


@pytest.fixture
def archive_copy(get_test_data: Callable[[str], Path], tmp_path: Path) -> Callable[[str], Path]:
    '''Copy a test archive into a private directory.'''
    def f(name: str) -> Path:
        path = tmp_path / name
        copyfile(get_test_data(name), path)
        return path

    return f


def test_archive_handles_bounded(archive_copy: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Archive nodes MUST NOT keep more than the pool limit of archive handles open.'''
    path = archive_copy('case1.zip')
    fill_handle_pool(path)
    counts = {'open': 0, 'close': 0}
    open_handle, close_handle = Zip._open_handle, Zip._close_handle

    def counting_open(self: Zip) -> ZipFile:
        counts['open'] += 1
        return open_handle(self)

    def counting_close(handle: object) -> None:
        counts['close'] += 1
        close_handle(handle)

    monkeypatch.setattr(Zip, '_open_handle', counting_open)
    monkeypatch.setattr(Zip, '_close_handle', staticmethod(counting_close))
    archives = tuple(Zip(path) for _ in range(node_module.ARCHIVE_HANDLE_LIMIT * 3))
    assert counts['open'] == len(archives)
    assert counts['open'] - counts['close'] <= node_module.ARCHIVE_HANDLE_LIMIT
    assert all(a.members == ('test.dat',) for a in archives)


@pytest.mark.parametrize('backend, name', ARCHIVE_BACKENDS)
def test_archive_handle_reopened(backend: str, name: str, archive_copy: Callable[[str], Path]) -> None:
    '''An archive whose handle was evicted MUST reopen it on demand.'''
    path = archive_copy(name)
    archive = archive_backend(backend)(path)

    with archive.open_member('test.dat') as member:
        expected = member.read()

    fill_handle_pool(archive_copy('case1.zip'))

    with archive.open_member('test.dat') as member:
        assert member.read() == expected


@pytest.mark.parametrize('backend, name', ARCHIVE_BACKENDS)
def test_member_survives_eviction(backend: str, name: str, archive_copy: Callable[[str], Path]) -> None:
    '''A member stream opened before its handle is evicted MUST remain readable.'''
    path = archive_copy(name)
    archive = archive_backend(backend)(path)

    with Zip(archive_copy('case1.zip')).open_member('test.dat') as member:
        expected = member.read()

    with archive.open_member('test.dat') as member:
        fill_handle_pool(archive_copy('case1.zip'))
        assert member.read() == expected


def test_leased_handle_survives_eviction(archive_copy: Callable[[str], Path]) -> None:
    '''A leased handle MUST stay open through eviction and close when the lease ends.'''
    archive = Zip(archive_copy('case1.zip'))

    with archive._handle() as handle:
        assert isinstance(handle, ZipFile)
        fill_handle_pool(archive_copy('case1.zip'))
        assert handle.fp is not None
        assert handle.read('test.dat')

    assert handle.fp is None


def test_open_handle_required(tmp_path: Path) -> None:
    '''Backends that use _handle() without implementing the handle hooks MUST fail loudly.'''
    with pytest.raises(NotImplementedError):
        Archive._open_handle(Zip.__new__(Zip))

    with pytest.raises(NotImplementedError):
        Archive._close_handle(object())


CONCURRENT_READ_SCRIPT: Final = '''
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile

if sys.argv[1] == 'SevenZip':
    sys.modules['frit.native.seven_zip._seven_zip'] = None

import frit.core.file.container.seven_zip

# NativeSevenZip only exists with frit.native.seven_zip.
backend = getattr(frit.core.file.container.seven_zip, sys.argv[1])
archive = backend(Path(sys.argv[2]))

with ZipFile(sys.argv[3]) as reference:
    expected = {name: reference.read(name) for name in reference.namelist()}

def read(index):
    name = sorted(expected)[index % len(expected)]
    with archive.open_member(name) as member:
        return member.read() == expected[name]

with ThreadPoolExecutor(max_workers=8) as executor:
    assert all(executor.map(read, range(200)))
'''


@pytest.mark.parametrize('backend, name', (
    pytest.param('NativeSevenZip', 'case2.7z', marks=requires_native('seven_zip')),
    ('SevenZip', 'case2.7z'),
))
def test_concurrent_member_reads(backend: str, name: str, get_test_data: Callable[[str], Path]) -> None:
    '''Concurrent reads through one archive MUST each return the right member data.

       This runs in a subprocess because unserialized access to a
       non-thread-safe backend can crash the interpreter.'''
    result = subprocess.run(
        (sys.executable, '-c', CONCURRENT_READ_SCRIPT, backend, str(get_test_data(name)), str(get_test_data('case2.zip'))),
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('backend, name, exclusive', (
    ('SevenZip', 'case1.7z', True),
    ('Zip', 'case1.zip', False),
))
def test_handle_exclusive(backend: str, name: str, exclusive: bool, archive_copy: Callable[[str], Path]) -> None:
    '''Handles of backends that are not thread-safe MUST be used by one thread at a time.'''
    archive = archive_backend(backend)(archive_copy(name))
    entered = Event()

    def other() -> None:
        with archive._handle():
            entered.set()

    with archive._handle():
        with archive._handle():
            thread = Thread(target=other, daemon=True)
            thread.start()
            assert entered.wait(0.2) is not exclusive

    assert entered.wait(5)
    thread.join(5)


def test_evicted_handle_stays_exclusive(archive_copy: Callable[[str], Path]) -> None:
    '''Evicting a handle in use MUST NOT let another thread use it, and it MUST close once released.'''
    archive = Zip(archive_copy('case1.zip'))
    entered = Event()
    used: list[object] = []

    def other() -> None:
        with archive._handle() as handle:
            used.append(handle)
            entered.set()

    with archive._handle() as handle:
        assert isinstance(handle, ZipFile)
        fill_handle_pool(archive_copy('case2.zip'))
        thread = Thread(target=other, daemon=True)
        thread.start()
        assert entered.wait(5)
        assert used[0] is not handle
        assert handle.fp is not None

    thread.join(5)
    assert handle.fp is None


def _single_member_zip(directory: Path) -> Path:
    path = directory / 'single.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('member.bin', b'member')
    return path


def test_node_contains(tmp_path: Path) -> None:
    '''Nodes MUST contain their own path and paths beneath it, given as Paths or Nodes.'''
    node = Node(tmp_path / 'dir')
    assert tmp_path / 'dir' in node
    assert tmp_path / 'dir' / 'child' / 'file' in node
    assert Node(tmp_path / 'dir' / 'child') in node
    assert tmp_path not in node
    assert tmp_path / 'dirx' not in node
    assert Node(tmp_path / 'other') not in node
    assert 'dir' not in node


def test_extension_case_insensitive(tmp_path: Path) -> None:
    '''Container extensions MUST match regardless of case.'''
    path = tmp_path / 'GAME.ZIP'
    with ZipFile(path, 'w') as archive:
        archive.writestr('GAME.NES', b'rom')
    assert Zip.file_match(path) == FormatMatch.FULL_MATCH


def test_container_match_ignore_extensions(tmp_path: Path) -> None:
    '''Container detection with ignore_extensions=True MUST match by structure regardless of extension.'''
    path = tmp_path / 'archive.dat'
    with ZipFile(path, 'w') as archive:
        archive.writestr('GAME.NES', b'rom')
    not_zip = tmp_path / 'plain.zip'
    not_zip.write_bytes(b'not a zip')

    assert Zip.file_match(path) == FormatMatch.NO_MATCH
    assert Zip.file_match(path, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH
    assert Zip.file_match(not_zip, ignore_extensions=True) == FormatMatch.NO_MATCH


def test_archive_is_not_a_file(tmp_path: Path) -> None:
    '''Archives MUST NOT be usable as a single file, even if they hold only one member.'''
    archive = get_node(_single_member_zip(tmp_path))
    assert isinstance(archive, Archive)
    assert not isinstance(archive, (CompressedFile, FileBase))
    for name in ('default_member', 'extract', 'open'):
        assert not hasattr(archive, name), name
    with pytest.raises(InvalidPath):
        open_file(archive.path)


@requires_native('zip')
def test_check_flags_defaults() -> None:
    '''Flags that are not given MUST take their declared defaults.

       Without frit.native.zip, ZIP archives are not TorrentZip by default.'''
    assert Zip.check_flags({}) == {'type': 'torrentzip'}
    assert Zip.check_flags({'type': 'zip'}) == {'type': 'zip'}
    assert Zstd.check_flags({}) == {}


@pytest.mark.parametrize('flags, message', (
    ({'level': 1}, "Unknown flag 'level'"),
    ({'type': 1}, 'must be of type str'),
    ({'type': True}, 'must be of type str'),
    ({'type': 'rar'}, 'must be one of: torrentzip, rvzstd, zip'),
))
def test_check_flags_invalid(flags: dict[str, CreateFlagValue], message: str) -> None:
    '''Unknown flags, values of the wrong type, and values outside of the choices MUST raise ValueError.'''
    with pytest.raises(ValueError, match=message):
        Zip.check_flags(flags)


#: Every type of archive that can be written, with the native packages it needs.
WRITABLE_ARCHIVES: Final = (
    pytest.param('zip', {'type': 'zip'}, id='zip'),
    pytest.param('zip', {'type': 'torrentzip'}, id='torrentzip', marks=requires_native('zip')),
    pytest.param('zip', {'type': 'rvzstd'}, id='rvzstd', marks=requires_native('zip')),
    pytest.param('7z', {}, id='7z', marks=requires_native('seven_zip')),
)


def _writable(fmt: str) -> type[WritableArchive[Any]]:
    return cast('type[WritableArchive[Any]]', CONTAINER_REGISTRY[fmt])


def test_writable_archives() -> None:
    '''The tests below MUST cover every archive format that can be written.'''
    writable = {name for name in CONTAINER_REGISTRY if issubclass(CONTAINER_REGISTRY[name], WritableArchive)}
    assert writable <= {'zip', '7z'}


@pytest.mark.parametrize(('fmt', 'flags'), WRITABLE_ARCHIVES)
def test_create_from_members(fmt: str, flags: dict[str, CreateFlagValue], tmp_path: Path) -> None:
    '''An archive MUST be created from streams, each of which MUST be opened once and closed.'''
    data = {'b/c.bin': b'second', 'a.bin': b'first', 'empty': b''}
    calls: list[str] = []

    @contextmanager
    def opened(name: str) -> Iterator[BytesIO]:
        calls.append(f'open {name}')
        yield BytesIO(data[name])
        calls.append(f'close {name}')

    archive = _writable(fmt).create_from_members(((name, partial(opened, name)) for name in data), tmp_path / 'target', flags)

    assert sorted(calls) == sorted(f'{action} {name}' for action in ('open', 'close') for name in data)
    assert set(archive.members) == set(data)

    for name, value in data.items():
        with archive.open_member(name) as stream:
            assert stream.read() == value


@pytest.mark.parametrize(('fmt', 'flags'), WRITABLE_ARCHIVES)
def test_create_from_members_failure(fmt: str, flags: dict[str, CreateFlagValue], tmp_path: Path) -> None:
    '''A member that cannot be opened MUST be an error that leaves no archive, and bad flags MUST be refused before opening any.'''
    container = _writable(fmt)
    target = tmp_path / 'target'

    def fail() -> BytesIO:
        raise EOFError('damaged')

    with pytest.raises(EOFError, match='damaged'):
        container.create_from_members((('a', lambda: BytesIO(b'a')), ('b', fail)), target, flags)
    assert not target.exists()

    with pytest.raises(ValueError, match='Unknown flag'):
        container.create_from_members((('b', fail),), target, {'unknown': True})
    assert not target.exists()


@pytest.mark.parametrize(('fmt', 'flags'), WRITABLE_ARCHIVES)
def test_is_valid_output(fmt: str, flags: dict[str, CreateFlagValue], tmp_path: Path) -> None:
    '''What a format writes MUST be a valid example for the same flags, and other files MUST NOT be.'''
    container = _writable(fmt)
    target, other = tmp_path / 'target', tmp_path / 'other'
    container.create_from_members((('a', lambda: BytesIO(b'a')),), target, flags)
    other.write_bytes(b'something else')

    assert container.is_valid_output(target, flags)
    assert not container.is_valid_output(other, flags)
    assert not container.is_valid_output(tmp_path / 'missing', flags)

    with pytest.raises(ValueError, match='Unknown flag'):
        container.is_valid_output(target, {'unknown': True})


@pytest.mark.parametrize('container', (Zip, Zstd))
def test_create_invalid_flags(container: type[Zip] | type[Zstd], tmp_path: Path) -> None:
    '''Invalid creation flags MUST raise ValueError before the target is created.'''
    source = tmp_path / 'source.bin'
    source.write_bytes(b'source')
    target = tmp_path / 'target'

    with pytest.raises(ValueError, match='Unknown flag'):
        container.create(source, target, {'unknown': True})

    assert not target.exists()


def test_container_info_flags() -> None:
    '''Container format information MUST describe the creation flags of the format.'''
    assert Zip.META.info['writable'] is True
    assert Zip.META.info['create_flags'] == {
        'type': {
            'type': 'str',
            'default': 'torrentzip',
            'description': Zip.META.create_flags['type'].doc,
            'choices': ('torrentzip', 'rvzstd', 'zip'),
        },
    }
    assert Zstd.META.info['create_flags'] == {}


def test_container_info_flags_without_choices(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Flags without choices MUST NOT list any.'''
    flag = CreateFlag(type=bool, default=False, doc='A flag.')
    monkeypatch.setattr(Zstd, 'META', Zstd.META.__class__(**{
        name: getattr(Zstd.META, name) for name in Zstd.META.__dataclass_fields__
    } | {'create_flags': frozendict({'flag': flag})}))

    assert Zstd.META.info['create_flags'] == {'flag': {'type': 'bool', 'default': False, 'description': 'A flag.'}}


def test_read_only_container_flags() -> None:
    '''Container formats that cannot be written MUST NOT declare creation flags.'''
    with pytest.raises(TypeError, match='Only writable container formats'):
        class ReadOnly(  # noqa: F841
            CompressedFile,
            name='Read-only test container',
            id='read-only-test',
            create_flags=frozendict({'flag': CreateFlag(type=bool, default=False, doc='A flag.')}),
        ):
            __slots__ = ()

            @classmethod
            def _structure_match(cls: type[ReadOnly], path: Path) -> bool:
                return False


def test_convert_flags(tmp_path: Path) -> None:
    '''Converting a container MUST pass the creation flags to the target format.'''
    source_path = tmp_path / 'source.zip'
    target_path = tmp_path / 'target.zip'

    with ZipFile(source_path, 'w') as source:
        source.writestr('b.bin', b'second')
        source.writestr('a.bin', b'first')

    Zip(source_path).convert(Zip, target_path, {'type': 'zip'})

    with ZipFile(target_path) as target:
        assert target.namelist() == ['b.bin', 'a.bin']
        assert target.comment == b''


def test_compressed_file_file_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''CompressedFile.file_name MUST strip only the outermost matching file extension.'''
    path = tmp_path / 'Game.TAR.ZST'
    path.write_bytes(b'')
    file = Zstd(path)

    monkeypatch.setattr(Zstd, 'META', Zstd.META.__class__(**{
        name: getattr(Zstd.META, name) for name in Zstd.META.__dataclass_fields__
    } | {'file_extensions': frozenset({'.zst', '.tar.zst'})}))
    assert file.file_name == 'Game.TAR'

    monkeypatch.setattr(Zstd, 'META', Zstd.META.__class__(**{
        name: getattr(Zstd.META, name) for name in Zstd.META.__dataclass_fields__
    } | {'file_extensions': frozenset({'.gz'})}))
    assert file.file_name == 'Game.TAR.ZST'


def test_get_node_skip_container_formats(tmp_path: Path) -> None:
    '''Files in excluded container formats MUST be plain files, and paths within them MUST NOT exist.'''
    path = tmp_path / 'set.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr('dir/game.bin', b'data')

    skipped = get_node(path, skip_container_formats=('zip',))
    assert type(skipped) is File
    assert skipped.skip_container_formats == frozenset({'zip'})
    assert isinstance(get_node(path), Archive)
    assert get_node(path).skip_container_formats == frozenset()

    member = get_node(path / 'dir' / 'game.bin', skip_container_formats=('zip',))
    assert type(member) is Node
    assert type(get_node(path / 'dir' / 'game.bin')) is ArchiveMemberFile

    with pytest.raises(InvalidPath):
        open_file(path / 'dir' / 'game.bin', skip_container_formats=('zip',))


def test_get_node_skip_container_alias(tmp_path: Path) -> None:
    '''Container formats MUST also be excluded by their aliases.'''
    path = tmp_path / 'game.bin.gz'
    path.write_bytes(gzip.compress(b'data'))

    assert isinstance(get_node(path), CompressedFile)
    assert type(get_node(path, skip_container_formats=('gz',))) is File


def test_get_node_skip_container_propagates(tmp_path: Path) -> None:
    '''Nodes returned by a node MUST be looked up with the container formats it was looked up with excluded.'''
    path = tmp_path / 'set.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr('inner.zip', b'')

    directory = get_node(tmp_path, skip_container_formats=('zip',))
    assert isinstance(directory, Directory)
    assert tuple(map(type, directory.children)) == (File,)
    assert get_node(path, skip_container_formats=('zip',)).parent is directory

    member, = cast(Archive, get_node(path, skip_container_formats=('gzip',))).children
    assert member.skip_container_formats == frozenset({'gzip'})
    assert cast(ArchiveMemberFile, member).archive.skip_container_formats == frozenset({'gzip'})


def test_check_structure(tmp_path: Path) -> None:
    '''Structure checks MUST ignore the file name, and MUST fail for paths that are not files.'''
    path = tmp_path / 'set.bin'

    with ZipFile(path, 'w') as archive:
        archive.writestr('game.bin', b'data')

    assert Zip.check_structure(path)
    assert not Zip.check_structure(tmp_path)
    assert not Zip.check_structure(tmp_path / 'missing.zip')
    (tmp_path / 'bad.zip').write_bytes(b'not a ZIP archive')
    assert not Zip.check_structure(tmp_path / 'bad.zip')


def test_node_path_operations(tmp_path: Path) -> None:
    node = Node(str(tmp_path / 'a'))
    same = Node(tmp_path / 'a')
    later = Node(tmp_path / 'b')
    assert node.path == tmp_path / 'a'
    assert bytes(node) == os.fsencode(node.path)
    assert os.fspath(node) == str(node.path)
    assert hash(node) == hash(node.path)
    assert node == same
    assert node == node.path
    assert node != object()
    assert node < later and node <= later and node <= same
    assert later > node and later >= node and node >= same
    for other in (object(), 'a', tmp_path / 'a'):
        assert not node.__lt__(other)
        assert not node.__le__(other)
        assert not node.__gt__(other)
        assert not node.__ge__(other)
    assert (node / 'child').path == node.path / 'child'
    assert ('parent' / Node('a')).path.parts == ('parent', 'a')


def test_file_copy_from(tmp_path: Path) -> None:
    source_path = tmp_path / 'source'
    source_path.write_bytes(b'prefix contents')
    target = File(tmp_path / 'target')
    target.path.write_bytes(b'old contents that must be truncated')
    with source_path.open('rb') as source:
        source.seek(7)
        target.copy_from(source)
        assert not source.closed
    assert target.path.read_bytes() == b'prefix contents'


def test_create_archive_from_directory_node(tmp_path: Path) -> None:
    directory = tmp_path / 'tree'
    (directory / 'nested').mkdir(parents=True)
    (directory / 'empty').mkdir()
    (directory / 'one').write_bytes(b'first')
    (directory / 'nested' / 'two').write_bytes(b'second')
    target = tmp_path / 'tree.zip'
    Zip.create(Directory(directory), target, {'type': 'zip'})
    with ZipFile(target) as archive:
        assert {name: archive.read(name) for name in archive.namelist()} == {
            'one': b'first', 'nested/two': b'second',
        }


def test_archive_member_invalid_operations(tmp_path: Path) -> None:
    path = _single_member_zip(tmp_path)
    member = get_node(path / 'member.bin', ArchiveMemberFile)
    with pytest.raises(ValueError, match='only be opened for reading'):
        member.open('w')
    for invalid in (tmp_path / 'missing' / 'member', path):
        with pytest.raises(ValueError, match='not within a parent archive'):
            ArchiveMemberFile(invalid)
    with open_file(path / 'member.bin') as opened:
        assert Zip.file_match(opened) is FormatMatch.NO_MATCH


def test_compressed_open_raw(tmp_path: Path) -> None:
    path = tmp_path / 'file.gz'
    expected = gzip.compress(b'contents', mtime=0)
    path.write_bytes(expected)
    from frit.core.file.container.gzip import GZip
    with GZip(path).open_raw('r') as source:
        assert source.read() == expected


@pytest.mark.parametrize(('kind', 'compressed'), (
    *((kind, False) for kind in ('archive', 'compressed', 'file', 'directory', 'directory-path', 'path')),
    *((kind, True) for kind in ('archive', 'compressed', 'file', 'path')),
))
def test_observe_creation(tmp_path: Path, kind: str, compressed: bool) -> None:
    '''Container creation MUST report every uncompressed byte read from each type of source to the observer.'''
    from frit.core.file.container.gzip import GZip

    data = b'0123456789' * 5
    tree = tmp_path / 'tree'
    tree.mkdir()
    (tree / 'one').write_bytes(data)
    plain = tmp_path / 'plain.bin'
    plain.write_bytes(data)
    if kind == 'archive':
        with ZipFile(tmp_path / 'source.zip', 'w') as archive:
            archive.writestr('one', data)
    gz = tmp_path / 'source.gz'
    gz.write_bytes(gzip.compress(data))
    sources: dict[str, Callable[[], Node | Path]] = {
        'archive': lambda: get_node(tmp_path / 'source.zip'),
        'compressed': lambda: get_node(gz),
        'file': lambda: File(plain),
        'directory': lambda: Directory(tree),
        'directory-path': lambda: tree,
        'path': lambda: plain,
    }
    source = sources[kind]()
    reported: list[int] = []
    with observe_creation(reported.append):
        if compressed:
            GZip.create(source, tmp_path / 'target.gz')
        else:
            Zip.create(source, tmp_path / 'target.zip', {'type': 'zip'})
    assert sum(reported) == len(data)
    assert all(reported)


def test_recorded_size_defaults(tmp_path: Path) -> None:
    '''Files, compressed files, and archive members MUST have no recorded size unless their format provides one.'''
    plain = tmp_path / 'plain.bin'
    plain.write_bytes(b'contents')
    compressed = tmp_path / 'data.gz'
    compressed.write_bytes(gzip.compress(b'contents'))
    archive = tmp_path / 'archive.zip'

    with ZipFile(archive, 'w') as source:
        source.writestr('game.bin', b'contents')

    assert get_node(plain, File).recorded_size() is None
    node = get_node(compressed)
    assert isinstance(node, CompressedFile)
    assert node.recorded_size() is None
    assert Archive.member_recorded_size(get_node(archive, Zip), 'game.bin') is None


def test_archive_member_recorded_size(tmp_path: Path) -> None:
    '''Archive members MUST report the size their archive records for them.'''
    archive = tmp_path / 'archive.zip'

    with ZipFile(archive, 'w') as source:
        source.writestr('game.bin', b'contents')
        source.writestr('empty/', b'')

    node = get_node(archive, Zip)
    member = get_node(archive / 'game.bin')
    assert isinstance(member, ArchiveMemberFile)
    assert member.recorded_size() == 8
    assert node.member_recorded_size('empty/') == 0

    with pytest.raises(KeyError):
        node.member_recorded_size('missing.bin')


def _compressed(kind: str, path: Path, data: bytes) -> CompressedFile:
    '''Write `data` compressed in one of the formats read through a SpooledSequentialFile.'''
    import lzma

    from compression import zstd

    from frit.core.file.container.gzip import GZip
    from frit.core.file.container.xz import XZ

    match kind:
        case 'gzip':
            path.write_bytes(gzip.compress(data))
            return GZip(path)
        case 'xz':
            path.write_bytes(lzma.compress(data))
            return XZ(path)
        case _:
            path.write_bytes(zstd.compress(data))
            return Zstd(path)


@pytest.mark.parametrize('kind, recorded', (('gzip', False), ('xz', True), ('zstd', True)))
def test_compressed_random_access(kind: str, recorded: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Compressed data MUST be decompressed once whatever order it is read in.

       Its end MUST be found without decompressing it when the size is recorded.'''
    from frit.core.file.expansion import LimitedExpansionReader
    from frit.core.file.sequential import SpooledSequentialFile

    data = bytes(range(0x100)) * 0x2000
    node = _compressed(kind, tmp_path / f'data.{kind}', data)
    opened: list[int] = []
    original = LimitedExpansionReader.read

    def counted(self: LimitedExpansionReader, size: int = -1) -> bytes:
        ret = original(self, size)
        opened.append(len(ret))
        return ret

    monkeypatch.setattr(LimitedExpansionReader, 'read', counted)

    with node.open('r') as stream:
        assert isinstance(stream, SpooledSequentialFile)
        assert stream.seek(-4, os.SEEK_END) == len(data) - 4
        assert (sum(opened) == 0) == recorded
        assert stream.read() == data[-4:]
        stream.seek(0)
        assert stream.read(0x10) == data[:0x10]

    assert sum(opened) == len(data)


@pytest.mark.parametrize('kind', ('gzip', 'xz', 'zstd'))
def test_compressed_copy_sequential(kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Copying compressed data MUST read it once from start to end, without a SpooledSequentialFile.'''
    from io import BytesIO

    from frit.core.file.sequential import SpooledSequentialFile

    data = b'payload' * 0x100
    node = _compressed(kind, tmp_path / f'data.{kind}', data)

    with node.open_sequential() as stream:
        assert not isinstance(stream, SpooledSequentialFile)

    monkeypatch.setattr(type(node), 'open', lambda *_args: pytest.fail('open() used for a sequential copy'))
    target = BytesIO()
    node.copy_to(target)
    assert target.getvalue() == data


def test_compressed_open_sequential_default(tmp_path: Path) -> None:
    '''Compressed formats without a sequential stream of their own MUST fall back to open('r').'''
    import bz2

    path = tmp_path / 'data.bz2'
    path.write_bytes(bz2.compress(b'payload'))
    node = get_node(path)
    assert isinstance(node, CompressedFile)

    with node.open_sequential() as stream:
        assert stream.read() == b'payload'


def test_base_verification_rejects_duplicate_member(tmp_path: Path) -> None:
    path = tmp_path / 'duplicates.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('same', b'first')
        with pytest.warns(UserWarning, match='Duplicate name'):
            archive.writestr('same', b'second')

    entries = Archive._verification_entries(Zip(path))
    name, hashes, open_member = next(entries)
    assert name == 'same'
    assert tuple(hashes()) == ('crc32',)
    with open_member() as source:
        assert source.read() in (b'first', b'second')
    with pytest.raises(ValueError, match='cannot address duplicate member'):
        next(entries)


def test_extract_directory_keeps_relative_descendants(tmp_path: Path) -> None:
    path = tmp_path / 'tree.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('prefix/nested/file', b'payload')
        archive.writestr('prefix/empty/', b'')
        archive.writestr('prefix-other/file', b'outside')
    target = tmp_path / 'out'
    Zip(path).extract_directory(Path('prefix'), target)
    assert (target / 'nested' / 'file').read_bytes() == b'payload'
    assert (target / 'empty').is_dir()
    assert sorted(child.name for child in target.iterdir()) == ['empty', 'nested']


@pytest.mark.parametrize(('prefix', 'message'), (
    ('missing', 'does not exist'),
    ('file', 'does not exist'),
    ('ambiguous', 'Conflicting archive paths'),
))
def test_extract_directory_rejects_missing_or_conflicting_prefix(tmp_path: Path, prefix: str, message: str) -> None:
    path = tmp_path / 'tree.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('file', b'file')
        archive.writestr('ambiguous', b'file')
        archive.writestr('ambiguous/child', b'child')
    target = tmp_path / 'out'
    with pytest.raises(ValueError, match=message):
        Zip(path).extract_directory(Path(prefix), target)
    assert not target.exists()


def test_node_misc_edge_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Cover File.copy_to, direct Container subclassing, Archive base defaults, and clean_member_path.'''
    from io import BytesIO

    from frit.core.file.node import ArchiveMemberBase, Container, File, clean_member_path

    # File.copy_to
    src = tmp_path / 'sample.bin'
    src.write_bytes(b'hello world')
    buf = BytesIO()
    File(src).copy_to(buf)
    assert buf.getvalue() == b'hello world'

    # Direct Container subclass rejected
    class _BadContainer(Container, base=True):
        __slots__ = ()

        @classmethod
        def _structure_match(cls: type[_BadContainer], path: Path) -> bool:
            return False

        def extract_all(self: _BadContainer, target: Path | Node, /) -> None:
            pass

    with pytest.raises(RuntimeError, match='cannot be subclassed directly'):
        _BadContainer(src)

    # Archive base defaults: member_hashes, member_digests, and empty _verification_entries
    empty_zip = tmp_path / 'empty.zip'
    with ZipFile(empty_zip, 'w'):
        pass
    z = Zip(empty_zip)
    assert Archive.member_hashes(z, 'missing') == {}
    assert Archive.member_digests(z, 'missing') == {}
    assert list(Archive._verification_entries(z)) == []

    tree_zip = tmp_path / 'tree.zip'
    with ZipFile(tree_zip, 'w') as archive:
        archive.writestr('prefix/sub/file.txt', b'data')

    # ArchiveMemberBase._get_archive returns None when _member_path raises ValueError
    monkeypatch.setattr(ArchiveMemberBase, '_member_path', classmethod(lambda cls, p, parent: (_ for _ in ()).throw(ValueError('bad'))))
    assert ArchiveMemberBase._get_archive(tree_zip / 'prefix/sub/file.txt', frozenset()) is None

    # clean_member_path with Windows-style sep/altsep
    monkeypatch.setattr(os.path, 'sep', '\\')
    monkeypatch.setattr(os.path, 'altsep', '/')
    assert clean_member_path('a/b\\c?.txt ') == 'a\\b\\c_.txt'


def test_extract_directory_rejects_links(tmp_path: Path) -> None:
    '''extract_directory() MUST reject a link in the target that is the parent of a member.'''
    require_symlinks(tmp_path, follow=False)
    tree_zip = tmp_path / 'tree.zip'
    with ZipFile(tree_zip, 'w') as archive:
        archive.writestr('prefix/sub/file.txt', b'data')
    target = tmp_path / 'out'
    target.mkdir()
    real_dir = tmp_path / 'real'
    real_dir.mkdir()
    (target / 'sub').symlink_to(real_dir)
    with pytest.raises(ValueError, match='must not contain links'):
        Zip(tree_zip).extract_directory(Path('prefix'), target)



def test_node_cache_read_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A node created in spite of a read error MUST NOT be reused.'''
    path = tmp_path / 'file.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('member', b'')
    match = Zip.file_match

    def fail(*args: object, **kwargs: object) -> FormatMatch:
        try:
            with note_read_errors():
                raise OSError(errno.EIO, 'failed')
        except OSError:
            return FormatMatch.NO_MATCH

    with monkeypatch.context() as patch:
        patch.setattr(Zip, 'file_match', fail)
        assert not isinstance(get_node(path), Zip)
    monkeypatch.setattr(Zip, 'file_match', match)
    node = get_node(path)
    assert isinstance(node, Zip)
    assert get_node(path) is node
