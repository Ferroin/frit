# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the container filesystem commands.'''

from typing import TYPE_CHECKING
lazy import json
lazy import os

lazy from pathlib import Path
lazy from zipfile import ZipFile

import pytest

lazy from click.testing import CliRunner

lazy from frit.core.file.container.zip import Zip
lazy from frit.frontend._common.container import container_tree, resolve_entry
lazy from frit.frontend.cli.container import fs
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.rom.mount._tree import Kind

if TYPE_CHECKING:
    from os import stat_result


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


def test_cat(gzip_file: Path) -> None:
    '''Cat MUST write only the decompressed bytes even when JSON output was selected.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'container', 'cat', str(gzip_file), '/game.bin'))
    assert result.exit_code == 0, result.output
    assert result.stdout_bytes == b'data'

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
