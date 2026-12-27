# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the container filesystem commands.'''

from typing import TYPE_CHECKING
lazy import errno
lazy import json
lazy import os
lazy import re

lazy from io import BytesIO
lazy from pathlib import Path
lazy from types import SimpleNamespace
lazy from zipfile import ZipFile

import pytest

lazy from click.testing import CliRunner

lazy from frit.core.file.container.zip import Zip
lazy from frit.frontend._common.container import File, UnsupportedContainerError, container_tree, resolve_entry
lazy from frit.frontend.cli.container import fs
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.rom.mount._tree import Kind
lazy from frit.frontend.cli.util import CLIError, ExitStatus
lazy from tests.helpers import require_symlinks

if TYPE_CHECKING:
    from os import stat_result

    from frit.frontend._common.container import Directory


def test_archive_paths_match_extraction(tmp_path: Path) -> None:
    '''Tree paths and extracted paths MUST use the same normalized destinations.'''
    source = tmp_path / 'odd.zip'
    with ZipFile(source, 'w') as archive:
        for name in ('/dir/', 'dir/./', '/dir/../game.bin'):
            archive.writestr(name, b'data')
    node = Zip(source)
    tree = container_tree(node)
    assert tuple(tree) == ('dir',)
    assert resolve_entry(tree, 'dir/game.bin')[0] == 'game.bin'

    node.extract_all(tmp_path / 'whole')
    assert (tmp_path / 'whole' / 'dir' / 'game.bin').read_bytes() == b'data'
    node.extract_directory(Path('dir'), tmp_path / 'subtree')
    assert (tmp_path / 'subtree' / 'game.bin').read_bytes() == b'data'


@pytest.mark.parametrize('member', ('dir/./game.bin', 'dir/game.bin/'))
def test_archive_normalized_collision(tmp_path: Path, member: str) -> None:
    '''Browsing and extraction MUST reject conflicting normalized destinations.'''
    source = tmp_path / 'collision.zip'
    with ZipFile(source, 'w') as archive:
        archive.writestr('dir/game.bin', b'first')
        archive.writestr(member, b'second')
    node = Zip(source)
    with pytest.raises(ValueError, match='Conflicting archive paths'):
        container_tree(node)
    with pytest.raises(OSError):
        node.extract_all(tmp_path / 'output')


def test_archive_nul_destination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A member containing NUL MUST be rejected before it is opened.'''
    source = tmp_path / 'invalid.zip'
    with ZipFile(source, 'w'):
        pass
    node = Zip(source)
    # ZipFile truncates NUL when writing names. Simulate an adapter that returns the original name.
    monkeypatch.setattr(Zip, 'members', property(lambda self: ('a\0b',)))
    with pytest.raises(ValueError, match='contains NUL'):
        container_tree(node)
    with pytest.raises(ValueError, match='contains NUL'):
        node.extract_all(tmp_path / 'output')


@pytest.mark.parametrize(('member', 'files', 'empty'), (
    ('', ('outside', 'dir/a', 'dir/deep/b'), 'dir/empty'),
    ('dir', ('a', 'deep/b'), 'empty'),
    ('dir/empty', (), ''),
))
def test_copy_directory(tmp_path: Path, member: str, files: tuple[str, ...], empty: str) -> None:
    '''Whole and partial archive copying MUST preserve relative paths, including empty directories.'''
    source = tmp_path / 'archive.zip'
    with ZipFile(source, 'w') as archive:
        for name in ('outside', 'dir/a', 'dir/deep/b'):
            archive.writestr(name, b'data')
        archive.writestr('dir/empty/', b'')
    output = tmp_path / 'output'
    result = CliRunner().invoke(CLI, ('container', 'cp', str(source), member or '/', str(output)))
    assert result.exit_code == 0, result.output
    assert result.stdout == ''
    assert tuple(sorted(path.relative_to(output).as_posix() for path in output.rglob('*') if path.is_file())) == tuple(sorted(files))
    assert all((output / name).read_bytes() == b'data' for name in files)
    assert (output / empty).is_dir()


@pytest.mark.parametrize('terminal', (False, True))
def test_copy_progress(tmp_path: Path, terminal: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Copy MUST show the uncompressed bytes copied out of their total on stderr, on a terminal only.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda stream: terminal and stream.name == '<stderr>')
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    source = tmp_path / 'archive.zip'
    with ZipFile(source, 'w') as archive:
        for name in ('a', 'dir/b', 'dir/c'):
            archive.writestr(name, b'data' * 4)
    result = CliRunner().invoke(CLI, ('container', 'cp', str(source), '/', str(tmp_path / 'output')))
    assert result.exit_code == 0, result.output
    assert result.stdout == ''
    assert ('Copying' in result.stderr) is terminal
    assert ('48/48 bytes' in unstyle(result.stderr)) is terminal


@pytest.mark.parametrize('directory', (False, True))
def test_copy_member(zip_file: Path, directory: bool) -> None:
    '''An individual archive member MUST copy as a file to either type of output path.'''
    output = zip_file.parent / 'destination'
    if directory:
        output.mkdir()
    result = CliRunner().invoke(CLI, ('container', 'cp', '--format', 'zip', str(zip_file), '/game.bin', str(output)))
    assert result.exit_code == 0, result.output
    actual = output / 'game.bin' if directory else output
    assert actual.read_bytes() == b'data'
    result = CliRunner().invoke(CLI, ('container', 'cp', str(zip_file), 'game.bin', str(output)))
    assert result.exit_code != 0
    assert 'Output already exists' in result.output
    assert actual.read_bytes() == b'data'


def test_copy_compressed(gzip_file: Path) -> None:
    '''Extraction to an existing directory MUST remove the compression extension from the filename.'''
    output = gzip_file.parent / 'extracted'
    output.mkdir()
    result = CliRunner().invoke(CLI, ('container', 'cp', str(gzip_file), '/', str(output)))
    assert result.exit_code == 0, result.output
    assert (output / 'game.bin').read_bytes() == b'data'


def test_copy_missing_member(zip_file: Path) -> None:
    '''Extraction MUST fail for a missing archive member.'''
    output = zip_file.parent / 'destination'
    result = CliRunner().invoke(CLI, ('container', 'cp', str(zip_file), 'missing', str(output)))
    assert result.exit_code != 0
    assert 'No such container path' in result.output
    assert not output.exists()


def test_copy_compressed_member(gzip_file: Path) -> None:
    '''Missing payload names in compressed files MUST fail.'''
    output = gzip_file.parent / 'destination'
    result = CliRunner().invoke(CLI, ('container', 'cp', str(gzip_file), 'missing', str(output)))
    assert result.exit_code != 0
    assert 'No such container path' in result.output
    assert not output.exists()


def test_archive_listing_and_stat(tmp_path: Path) -> None:
    '''Listing and stat MUST expose explicit and implied directories and uncompressed file sizes.'''
    source = tmp_path / 'archive.zip'
    with ZipFile(source, 'w') as archive:
        archive.writestr('dir/file', b'test')
        archive.writestr('empty/', b'')
        archive.writestr('../escape', b'unsafe')

    def query(command: str, path: str) -> object:
        result = CliRunner().invoke(CLI, ('--output-format', 'json', 'container', command, str(source), path))
        assert result.exit_code == 0, result.output
        return json.loads(result.stdout)

    assert query('ls', '/') == [
        {'name': 'dir', 'type': 'directory'},
        {'name': 'empty', 'type': 'directory'},
        {'name': 'escape', 'type': 'file'},
    ]
    assert query('ls', '/dir/file') == [{'name': 'file', 'type': 'file'}]
    assert query('ls', '/empty') == []
    assert query('stat', '/dir') == {'name': 'dir', 'type': 'directory', 'size': None}
    assert query('stat', '/dir/file') == {'name': 'file', 'type': 'file', 'size': 4}


@pytest.mark.parametrize('terminal', (False, True))
def test_cat(gzip_file: Path, terminal: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Cat MUST write only the decompressed bytes even when JSON output was selected, without status output.'''
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda stream: terminal and stream.name == '<stderr>')
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'container', 'cat', str(gzip_file), '/game.bin'))
    assert result.exit_code == 0, result.output
    assert result.stdout_bytes == b'data'
    assert result.stderr == ''

    result = CliRunner().invoke(CLI, ('container', 'cat', str(gzip_file), '/'))
    assert result.exit_code != 0
    assert 'Is a directory' in result.stderr
    assert not result.stdout_bytes


def test_copy_subdirectory_into_existing_directory(tmp_path: Path) -> None:
    '''Copying a named directory into an existing directory MUST keep the source basename.'''
    source = tmp_path / 'archive.zip'
    with ZipFile(source, 'w') as archive:
        archive.writestr('dir/a', b'a')
        archive.writestr('dir/b', b'b')
    output = tmp_path / 'output'
    (output / 'dir').mkdir(parents=True)
    (output / 'dir/b').write_bytes(b'existing')

    args = ('container', 'cp', str(source), 'dir', str(output))
    result = CliRunner().invoke(CLI, args)
    assert result.exit_code != 0
    assert 'Output already exists' in result.stderr
    assert not (output / 'dir/a').exists()
    assert (output / 'dir/b').read_bytes() == b'existing'

    (output / 'dir/b').unlink()
    result = CliRunner().invoke(CLI, args)
    assert result.exit_code == 0, result.output
    assert (output / 'dir/a').read_bytes() == b'a'
    assert (output / 'dir/b').read_bytes() == b'b'


@pytest.mark.parametrize(('path', 'error'), (('/../game.bin', 'Path escapes'), ('game.bin/', 'Not a directory')))
def test_invalid_path(zip_file: Path, path: str, error: str) -> None:
    '''Paths MUST remain within the container, and trailing slashes MUST denote directories.'''
    result = CliRunner().invoke(CLI, ('container', 'ls', str(zip_file), path))
    assert result.exit_code != 0
    assert error in result.stderr


def test_copy_missing_destination(zip_file: Path) -> None:
    '''Calling container cp without a destination MUST fail with a usage error.'''
    result = CliRunner().invoke(CLI, ('container', 'cp', str(zip_file)))
    assert result.exit_code == 2
    assert 'Missing argument DESTINATION.' in result.stderr


def test_mount(zip_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The mount backend MUST receive the archive root and seekable uncompressed data.'''
    mountpoint = tmp_path / 'mnt'
    mountpoint.mkdir()

    def mount(tree: fs.ContainerTree, source: Path, target: Path, status: stat_result) -> None:
        assert source == zip_file
        assert target == mountpoint
        root = tree.lookup(())
        assert tree.kind(root) is Kind.DIRECTORY
        assert tuple(name for name, _ in tree.entries(root)) == ('game.bin',)
        entry = tree.lookup(('GAME.BIN' if os.name == 'nt' else 'game.bin',))
        attrs = tree.attributes(entry)
        assert attrs.kind is Kind.FILE
        assert attrs.size == 4
        assert attrs.modified == status.st_mtime_ns
        assert attrs.mode == 0o444
        handle = tree.open(entry)
        assert tree.read(handle, 1, 2) == b'at'
        tree.release(handle)
        with pytest.raises(OSError, match='Bad file descriptor'):
            tree.read(handle, 0, 4)

    monkeypatch.setattr(fs, 'mount_tree', mount)
    result = CliRunner().invoke(CLI, ('container', 'mount', str(zip_file), str(mountpoint)))
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize(('error', 'message'), (
    (ImportError(), 'requires the mount extra'),
    (OSError(), 'is not available'),
    (RuntimeError(), 'Failed to mount'),
))
def test_mount_errors(zip_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, message: str) -> None:
    '''Mount backend failures MUST be reported as CLI errors.'''
    def fail(*args: object) -> None:
        raise error

    monkeypatch.setattr(fs, 'mount_tree', fail)
    result = CliRunner().invoke(CLI, ('container', 'mount', str(zip_file), str(tmp_path)))
    assert result.exit_code != 0
    assert message in result.stderr


def test_extract_removed() -> None:
    '''The container group MUST no longer register the extract command.'''
    result = CliRunner().invoke(CLI, ('container', 'extract', '--help'))
    assert result.exit_code == 2
    assert 'No such command' in result.stderr


@pytest.mark.parametrize('recorded', (True, False))
def test_stat_compressed_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recorded: bool) -> None:
    '''Stat MUST use the size a compressed file records without decompressing it, and otherwise measure it.'''
    import lzma

    from frit.core.file.container.xz import XZ

    source = tmp_path / 'data.bin.xz'
    source.write_bytes(lzma.compress(b'test' * 0x100))
    original = XZ.open
    opened: list[str] = []

    def open_stream(self: XZ, mode: str = 'r') -> object:
        opened.append(mode)
        return original(self, 'r')

    monkeypatch.setattr(XZ, 'open', open_stream)
    if not recorded:
        monkeypatch.setattr(XZ, 'recorded_size', lambda _self: None)
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'container', 'stat', str(source), '/data.bin'))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {'name': 'data.bin', 'type': 'file', 'size': 0x400}
    assert opened == ([] if recorded else ['r'])


def _file(data: bytes = b'data') -> File:
    return File(opener=lambda: BytesIO(data))


@pytest.mark.parametrize('name', ('../game.bin', 'dir/game.bin', '..', '.', ''))
def test_plan_unsafe_name(tmp_path: Path, name: str) -> None:
    '''Copies MUST reject entry names that are not a single host path component.'''
    with pytest.raises(ValueError, match='Unsafe container entry name'):
        fs._plan(name, _file(), tmp_path / 'output')


@pytest.mark.parametrize('name', ('a/b', '..', '.', ''))
def test_plan_unsafe_child_name(tmp_path: Path, name: str) -> None:
    '''Child names that would leave or alias their directory MUST be rejected before anything is copied.'''
    with pytest.raises(ValueError, match=f'Unsafe container entry name: {re.escape(repr(name))}'):
        fs._plan('/', {name: _file()}, tmp_path / 'output')
    assert not (tmp_path / 'output').exists()


@pytest.mark.parametrize('name', ('..', ''))
def test_tree_hides_special_names(name: str) -> None:
    '''Mount trees MUST neither list nor look up entries that would leave or alias their directory.'''
    tree = fs.ContainerTree({name: _file(), 'a.bin': _file()}, 0)
    assert [entry for entry, _ in tree.entries(tree.lookup(()))] == ['a.bin']
    with pytest.raises(FileNotFoundError):
        tree.lookup((name,))


def test_plan_link_destination(tmp_path: Path) -> None:
    (tmp_path / 'real').mkdir()
    require_symlinks(tmp_path)
    (tmp_path / 'link').symlink_to(tmp_path / 'real', target_is_directory=True)
    with pytest.raises(ValueError, match='Output is a link'):
        fs._plan('/', {'a': _file()}, tmp_path / 'link')


def test_plan_link_target(tmp_path: Path) -> None:
    '''A link inside the destination MUST be rejected rather than followed.'''
    output = tmp_path / 'output'
    output.mkdir()
    require_symlinks(tmp_path)
    (output / 'a').symlink_to(tmp_path / 'elsewhere')
    with pytest.raises(ValueError, match='Output is a link'):
        fs._plan('/', {'a': _file()}, output)
    assert not (tmp_path / 'elsewhere').exists()


def test_plan_file_in_place_of_directory(tmp_path: Path) -> None:
    output = tmp_path / 'output'
    output.mkdir()
    (output / 'd').write_bytes(b'')
    with pytest.raises(ValueError, match='Not a directory'):
        fs._plan('/', {'d': {}}, output)


@pytest.fixture
def tree() -> fs.ContainerTree:
    root: Directory = {'dir': {'game.bin': _file()}, 'top.bin': _file(b'top')}
    return fs.ContainerTree(root, 0x1234)


def test_tree_lookup_errors(tree: fs.ContainerTree) -> None:
    with pytest.raises(NotADirectoryError) as not_directory:
        tree.lookup(('top.bin', 'x'))
    assert not_directory.value.errno == errno.ENOTDIR
    with pytest.raises(FileNotFoundError) as missing:
        tree.lookup(('dir', 'missing.bin'))
    assert missing.value.errno == errno.ENOENT


@pytest.mark.parametrize(('name', 'found'), (('nt', True), ('posix', False)))
def test_tree_lookup_case(tree: fs.ContainerTree, monkeypatch: pytest.MonkeyPatch, name: str, found: bool) -> None:
    '''Lookups MUST ignore case only on Windows.'''
    monkeypatch.setattr(fs, 'os', SimpleNamespace(name=name))
    monkeypatch.setattr(fs.ntpath, 'isreserved', lambda _name: False)
    if found:
        assert tree.lookup(('DIR', 'GAME.BIN')) is tree.lookup(('dir', 'game.bin'))
    else:
        with pytest.raises(FileNotFoundError):
            tree.lookup(('DIR',))


def test_tree_file_operations(tree: fs.ContainerTree) -> None:
    '''Directory and file entries MUST reject operations that only apply to the other kind.'''
    directory = tree.lookup(('dir',))
    file = tree.lookup(('top.bin',))
    with pytest.raises(NotADirectoryError):
        tree.entries(file)
    with pytest.raises(IsADirectoryError) as is_directory:
        tree.open(directory)
    assert is_directory.value.errno == errno.EISDIR
    with pytest.raises(OSError) as not_link:
        tree.readlink(file)
    assert not_link.value.errno == errno.EINVAL
    attributes = tree.attributes(directory)
    assert (attributes.kind, attributes.size, attributes.mode, attributes.created) == (Kind.DIRECTORY, 0, 0o555, None)


def test_tree_close(tree: fs.ContainerTree) -> None:
    '''Closing the tree MUST release handles that were not released.'''
    handles = [tree.open(tree.lookup(('top.bin',))) for _ in range(2)]
    tree.release(handles[0])
    tree.release(handles[0])
    tree.close()
    with pytest.raises(OSError, match='Bad file descriptor'):
        tree.read(handles[1], 0, 1)


def test_cli_errors_not_wrapped(zip_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: object) -> None:
        raise CLIError('original message', ExitStatus.BAD_CONTAINER)

    monkeypatch.setattr(fs, 'resolve_entry', fail)
    result = CliRunner().invoke(CLI, ('container', 'ls', str(zip_file), '/'))
    assert result.exit_code == ExitStatus.BAD_CONTAINER
    assert 'original message' in result.stderr


def test_mount_not_directory(zip_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A missing mount point MUST be rejected outside Windows, where it may be a drive letter.'''
    monkeypatch.setattr(fs, 'os', SimpleNamespace(name='posix'))
    target = tmp_path / 'missing'
    result = CliRunner().invoke(CLI, ('container', 'mount', str(zip_file), str(target)))
    assert result.exit_code != 0
    assert 'Not a directory' in result.stderr


def test_mount_unsupported_container(zip_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unsupported(_container: object) -> None:
        raise UnsupportedContainerError('cannot be browsed')

    monkeypatch.setattr(fs, 'container_tree', unsupported)
    result = CliRunner().invoke(CLI, ('container', 'mount', str(zip_file), str(tmp_path)))
    assert result.exit_code != 0
    assert 'cannot be browsed' in result.stderr


def test_tree_caches_sizes() -> None:
    '''File sizes MUST be measured once per tree.'''
    measured: list[int] = []

    def recorded_size() -> int:
        measured.append(3)
        return 3

    file = File(opener=lambda: BytesIO(b'abc'), recorded_size=recorded_size)
    tree = fs.ContainerTree({'a': file}, 0)
    assert tree.attributes(file).size == tree.attributes(file).size == 3
    assert measured == [3]
