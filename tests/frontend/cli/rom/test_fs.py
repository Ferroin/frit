# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for filesystem commands and safe recursive extraction.'''

from typing import TYPE_CHECKING
lazy import os

lazy from io import BytesIO
lazy from pathlib import Path
lazy from types import SimpleNamespace

import pytest
lazy import yaml

lazy from click.testing import CliRunner, _NamedTextIOWrapper

from frit.frontend.cli.util import OutputFormat
lazy import frit.frontend.cli.rom.fs as fs_module

lazy from frit.core.rom.fs.fat import FATImage
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.rom import ROM
lazy from tests.core.formats.microsoft.helpers import Volume, dir_entry
lazy from tests.core.rom.fs.helpers import LINKED_TREE, MemoryImage
lazy from tests.frontend.cli.helpers import cli_error
lazy from tests.helpers import require_symlinks

if TYPE_CHECKING:
    from frit.core.rom.base import ROMFSImage


@pytest.fixture
def rom(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[str, ROMFSImage]]:
    volume = Volume()
    data = b'\x00\xffraw\r\n'
    cluster = volume.allocate(data)
    child = volume.allocate(dir_entry('INNER', cluster=cluster, size=len(data)))
    volume.add_root(0, dir_entry('FILE', cluster=cluster, size=len(data)))
    volume.add_root(1, dir_entry('SUB', attributes=0x10, cluster=child))
    volume.add_root(2, dir_entry('EMPTY', attributes=0x10, cluster=volume.allocate(bytes(volume.cluster_size))))
    image = FATImage(BytesIO(bytes(volume.image)))
    parts: dict[str, ROMFSImage] = {'fs0': image, 'fs1': image}
    monkeypatch.setattr(fs_module, 'get_rom', lambda *args, **kwargs: {**parts, 'data': object()})
    path = tmp_path / 'image.rom'
    path.touch()
    return path, parts


@pytest.mark.parametrize('fmt', (OutputFormat.YAML, OutputFormat.JSON, OutputFormat.JSON_TERSE))
@pytest.mark.parametrize('path, expected', (
    ('/', [{'name': 'fs0', 'type': 'directory'}, {'name': 'fs1', 'type': 'directory'}]),
    ('fs0/SUB', [{'name': 'INNER', 'type': 'file'}]),
    ('fs0/SUB/../FILE', [{'name': 'FILE', 'type': 'file'}]),
    ('fs0/EMPTY', []),
))
def test_ls(rom: tuple[Path, dict[str, ROMFSImage]], fmt: OutputFormat, path: str, expected: object) -> None:
    '''Serialized listings MUST use structured name/type entries in every format.'''
    result = CliRunner().invoke(CLI, ('--output-format', fmt.value, 'rom', 'fs', 'ls', str(rom[0]), path))
    assert result.exit_code == 0, result.output
    assert yaml.safe_load(result.output) == expected


@pytest.mark.parametrize('path, name, kind, size', (
    ('/', '/', 'directory', None), ('fs0', 'fs0', 'directory', None), ('fs0/SUB', 'SUB', 'directory', None), ('fs0/FILE', 'FILE', 'file', 7),
))
def test_stat(rom: tuple[Path, dict[str, ROMFSImage]], path: str, name: str, kind: str, size: int | None) -> None:
    '''Stat MUST include names, types, sizes, and filesystem-specific metadata.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'fs', 'stat', str(rom[0]), path))
    assert result.exit_code == 0, result.output
    data = yaml.safe_load(result.output)
    assert (data['name'], data['type'], data['size']) == (name, kind, size)
    if path != '/':
        assert data.get('attributes') == (None if path == 'fs0' else 0x10 if kind == 'directory' else 0x20)


@pytest.mark.parametrize('fmt', tuple(OutputFormat))
@pytest.mark.parametrize('terminal', (False, True))
def test_cat(
    rom: tuple[Path, dict[str, ROMFSImage]], fmt: OutputFormat, terminal: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Cat MUST emit byte-exact binary data without status output.'''
    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda stream: terminal and stream.name == '<stderr>')
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    result = CliRunner().invoke(CLI, ('--output-format', fmt.value, 'rom', 'fs', 'cat', str(rom[0]), 'fs0/FILE'))
    assert result.exit_code == 0, result.output
    assert result.stdout_bytes == b'\x00\xffraw\r\n'
    assert result.stderr == ''
    result = CliRunner().invoke(CLI, ('--output-format', fmt.value, 'rom', '--', 'fs', '--', 'cat', str(rom[0]), 'fs0/FILE'))
    assert result.exit_code == 0, result.output
    assert result.stdout_bytes == b'\x00\xffraw\r\n'
    assert result.stderr == ''


@pytest.mark.parametrize('command, path, message', (
    ('ls', 'missing', 'No such ROM path'), ('stat', '../fs0', 'escapes'),
    ('cat', 'fs0', 'Is a directory'), ('ls', 'fs0/FILE/child', 'Not a directory'),
    ('stat', 'fs0/FILE/', 'Not a directory'), ('ls', 'fs0/FILE/..', 'Not a directory'),
))
def test_invalid_paths(rom: tuple[Path, dict[str, ROMFSImage]], command: str, path: str, message: str) -> None:
    '''Invalid paths and using files as directories MUST return useful errors.'''
    result = CliRunner().invoke(fs_module.FS, (command, str(rom[0]), path))
    assert result.exit_code != 0
    assert message in cli_error(result)


@pytest.mark.parametrize('source, existing', (('fs0/FILE', False), ('fs0/FILE', True), ('fs0/SUB', False), ('fs0/SUB', True)))
def test_cp(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path, source: str, existing: bool) -> None:
    '''Copy MUST use cp -R destination naming for files and directories.'''
    target = tmp_path / 'output'
    if existing:
        target.mkdir()
    result = CliRunner().invoke(fs_module.FS, ('cp', str(rom[0]), source, str(target)))
    assert result.exit_code == 0, result.output
    copied = target / source.split('/')[-1] if existing else target
    file = copied / 'INNER' if source.endswith('SUB') else copied
    assert file.read_bytes() == b'\x00\xffraw\r\n'


@pytest.mark.parametrize('terminal', (False, True))
def test_cp_progress(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path, terminal: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Copy MUST show the bytes of file contents copied out of their total on stderr, on a terminal only.'''
    from click import unstyle

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda stream: terminal and stream.name == '<stderr>')
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    result = CliRunner().invoke(CLI, ('rom', 'fs', 'cp', str(rom[0]), 'fs0/FILE', str(tmp_path / 'output')))
    assert result.exit_code == 0, result.output
    assert result.stdout == ''
    assert ('Copying' in result.stderr) is terminal
    assert ('7/7 bytes' in unstyle(result.stderr)) is terminal


def test_cp_root(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path) -> None:
    '''Copying the virtual root MUST extract each filesystem under its part name, including empty directories.'''
    target = tmp_path / 'output'
    result = CliRunner().invoke(fs_module.FS, ('cp', str(rom[0]), '/', str(target)))
    assert result.exit_code == 0, result.output
    assert (target / 'fs0/SUB/INNER').read_bytes() == b'\x00\xffraw\r\n'
    assert (target / 'fs1/EMPTY').is_dir()


@pytest.mark.parametrize('mode', ('file', 'directory', 'symlink', 'dangling'))
def test_cp_collision(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path, mode: str) -> None:
    '''Existing files and symbolic links MUST cause errors without changing their contents or targets.'''
    target = tmp_path / 'output'
    target.mkdir()
    existing = target / 'FILE'
    if mode == 'directory':
        existing.mkdir()
    elif mode in ('symlink', 'dangling'):
        require_symlinks(tmp_path)
        existing.symlink_to(tmp_path / ('image.rom' if mode == 'symlink' else 'absent'))
    else:
        existing.write_bytes(b'preserved')
    result = CliRunner().invoke(fs_module.FS, ('cp', str(rom[0]), 'fs0/FILE', str(target)))
    assert result.exit_code != 0
    assert rom[0].read_bytes() == b''
    if mode == 'file':
        assert existing.read_bytes() == b'preserved'
    if mode == 'dangling':
        assert not (tmp_path / 'absent').exists()


def test_cp_merge_and_preflight(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path) -> None:
    '''Directories MUST merge; an existing nested file MUST be detected before extraction begins.'''
    target = tmp_path / 'output'
    (target / 'fs0/SUB').mkdir(parents=True)
    (target / 'fs0/SUB/INNER').write_bytes(b'preserved')
    result = CliRunner().invoke(fs_module.FS, ('cp', str(rom[0]), '/', str(target)))
    assert result.exit_code != 0
    assert not (target / 'fs0/FILE').exists()
    (target / 'fs0/SUB/INNER').unlink()
    result = CliRunner().invoke(fs_module.FS, ('cp', str(rom[0]), '/', str(target)))
    assert result.exit_code == 0, result.output


def test_registration() -> None:
    '''The ROM group MUST expose all filesystem commands and document raw cat output.'''
    result = CliRunner().invoke(ROM, ('fs', 'cat', '--help'))
    assert result.exit_code == 0, result.output
    assert 'Always ignores the selected output format' in result.output


def test_empty_root_and_dot(rom: tuple[Path, dict[str, ROMFSImage]]) -> None:
    '''The virtual root MUST accept dot paths and remain listable when no filesystem exists.'''
    rom[1].clear()
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'fs', 'ls', str(rom[0]), './'))
    assert result.exit_code == 0, result.output
    assert yaml.safe_load(result.output) == []


@pytest.mark.parametrize('name', ('..', '.', 'a/b', '\0', ''))
def test_cp_unsafe_names(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path, name: str) -> None:
    '''Unsafe part names MUST be rejected before creating any output directories.'''
    image = rom[1]['fs0']
    rom[1].clear()
    rom[1][name] = image
    destination = tmp_path / 'output'
    result = CliRunner().invoke(fs_module.FS, ('cp', str(rom[0]), '/', str(destination)))
    assert result.exit_code != 0
    assert 'Unsafe ROM entry name' in cli_error(result)
    assert not destination.exists()


def test_cp_directory_to_file(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path) -> None:
    '''Copying a directory onto an existing file MUST fail without modifying the file.'''
    destination = tmp_path / 'output'
    destination.write_bytes(b'preserved')
    result = CliRunner().invoke(fs_module.FS, ('cp', str(rom[0]), 'fs0/SUB', str(destination)))
    assert result.exit_code != 0
    assert 'Not a directory' in cli_error(result)
    assert destination.read_bytes() == b'preserved'


def test_filesystem_error(rom: tuple[Path, dict[str, ROMFSImage]], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Malformed filesystem data MUST become a CLI error rather than an uncaught exception.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise ValueError('Malformed filesystem')

    monkeypatch.setattr(fs_module, 'resolve_entries', fail)
    result = CliRunner().invoke(fs_module.FS, ('ls', str(rom[0]), '/'))
    assert result.exit_code != 0
    assert 'Malformed filesystem' in cli_error(result)


def test_cp_parent_symlink(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path) -> None:
    '''User-selected parent directories MAY be reached through symlinks, as with cp -R.'''
    directory = tmp_path / 'real'
    directory.mkdir()
    alias = tmp_path / 'alias'
    require_symlinks(tmp_path)
    alias.symlink_to(directory, target_is_directory=True)
    result = CliRunner().invoke(fs_module.FS, ('cp', str(rom[0]), 'fs0/FILE', str(alias / 'output')))
    assert result.exit_code == 0, result.output
    assert (directory / 'output').read_bytes() == b'\x00\xffraw\r\n'


@pytest.fixture
def linked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(fs_module, 'get_rom', lambda *args, **kwargs: {'fs0': MemoryImage(LINKED_TREE)})
    path = tmp_path / 'linked.rom'
    path.touch()
    return path


def test_ls_and_stat_symlinks(linked: Path) -> None:
    '''ls and stat MUST report a final symbolic link itself, and follow intermediate ones.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'fs', 'ls', str(linked), 'fs0/dirlink'))
    assert yaml.safe_load(result.output) == [{'name': 'dirlink', 'type': 'symlink', 'target': 'dir'}]
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'fs', 'ls', str(linked), 'fs0/dirlink/'))
    assert {'name': 'f', 'type': 'file'} in yaml.safe_load(result.output)
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'fs', 'stat', str(linked), 'fs0/dirlink/abs'))
    assert yaml.safe_load(result.output) == {'name': 'abs', 'type': 'symlink', 'target': '/dir/f', 'size': 0}


@pytest.mark.parametrize(('options', 'path', 'output'), (
    ((), 'fs0/chain', b'data'),
    (('--symlinks', 'resolve'), 'fs0/dir/escape', b'data'),
    (('--symlinks', 'contents'), 'fs0/chain', b'rel'),
    (('--symlinks', 'contents'), 'fs0/dir/f', b'data'),
))
def test_cat_symlinks(linked: Path, options: tuple[str, ...], path: str, output: bytes) -> None:
    result = CliRunner().invoke(fs_module.FS, ('cat', *options, str(linked), path))
    assert result.exit_code == 0, result.output
    assert result.stdout_bytes == output


@pytest.mark.parametrize(('path', 'message'), (('fs0/dangling', 'Dangling'), ('fs0/loop', 'Too many'), ('fs0/dirlink', 'Is a directory')))
def test_cat_invalid_symlinks(linked: Path, path: str, message: str) -> None:
    result = CliRunner().invoke(fs_module.FS, ('cat', str(linked), path))
    assert result.exit_code != 0
    assert message in cli_error(result)


@pytest.mark.parametrize('mode', ('auto', 'link'))
def test_cp_symlinks_as_links(linked: Path, tmp_path: Path, mode: str) -> None:
    '''Symbolic links MUST be recreated with their recorded targets, even dangling or looping ones.'''
    require_symlinks(tmp_path)
    target = tmp_path / 'output'
    result = CliRunner().invoke(fs_module.FS, ('cp', '--symlinks', mode, str(linked), 'fs0', str(target)))
    assert result.exit_code == 0, result.output
    assert os.readlink(target / 'dir/abs') == os.path.join(os.sep, 'dir', 'f')
    assert os.readlink(target / 'loop') == 'loop'
    assert (target / 'rel').read_bytes() == b'data'
    assert (target / 'dir/f').read_bytes() == b'data'


def test_cp_symlinks_as_contents(linked: Path, tmp_path: Path) -> None:
    target = tmp_path / 'output'
    result = CliRunner().invoke(fs_module.FS, ('cp', '--symlinks', 'contents', str(linked), 'fs0', str(target)))
    assert result.exit_code == 0, result.output
    assert not (target / 'rel').is_symlink()
    assert (target / 'rel').read_bytes() == b'dir/f'
    assert (target / 'dir/up').read_bytes() == b'..'


def test_copy_empty_and_bytes_progress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''_copy MUST handle empty plans and report progress for in-memory bytes sources.'''
    from contextlib import nullcontext

    fs_module._copy(([], [], []))

    reported: list[int] = []
    monkeypatch.setattr(fs_module, 'copy_progress', lambda _desc, _total: nullcontext(reported.append))
    out = tmp_path / 'sub' / 'file.bin'
    fs_module._copy(([], [(b'hello', out)], []))
    assert out.read_bytes() == b'hello'
    assert reported == [5]


@pytest.mark.parametrize('unsupported', (False, True))
def test_cp_symlinks_resolved(linked: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
                              unsupported: bool) -> None:
    '''Resolved links MUST be copied as what they refer to; dangling links and links to directories being copied are skipped.'''
    options: tuple[str, ...] = ('--symlinks', 'resolve')
    if unsupported:
        monkeypatch.setattr(fs_module, '_symlinks_supported', lambda: False)
        options = ()
    target = tmp_path / 'output'
    result = CliRunner().invoke(fs_module.FS, ('cp', *options, str(linked), 'fs0', str(target)))
    assert result.exit_code == 0, result.output
    for name in ('rel', 'chain', 'dir/abs', 'dir/escape', 'dirlink/f', 'dirlink/abs'):
        path = target / name
        assert not path.is_symlink()
        assert path.read_bytes() == b'data'
    for name in ('dangling', 'loop', 'root', 'through', 'dir/up', 'dir/self', 'dirlink/up'):
        assert not (target / name).exists()
    assert 'Skipping' in caplog.text
    assert 'Dangling symbolic link: missing' in caplog.text
    assert 'Too many levels of symbolic links' in caplog.text
    assert 'symbolic link to a directory being copied' in caplog.text


def test_cp_resolved_final_link(linked: Path, tmp_path: Path) -> None:
    target = tmp_path / 'output'
    result = CliRunner().invoke(fs_module.FS, ('cp', '--symlinks', 'resolve', str(linked), 'fs0/dirlink', str(target)))
    assert result.exit_code == 0, result.output
    assert (target / 'f').read_bytes() == b'data'


def test_cp_link_collision(linked: Path, tmp_path: Path) -> None:
    target = tmp_path / 'output'
    target.mkdir()
    (target / 'rel').write_bytes(b'preserved')
    result = CliRunner().invoke(fs_module.FS, ('cp', '--symlinks', 'link', str(linked), 'fs0/rel', str(target)))
    assert result.exit_code != 0
    assert 'Output already exists' in cli_error(result)
    assert (target / 'rel').read_bytes() == b'preserved'


def test_cp_links_unsupported(linked: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fs_module, '_symlinks_supported', lambda: False)
    result = CliRunner().invoke(fs_module.FS, ('cp', '--symlinks', 'link', str(linked), 'fs0', str(tmp_path / 'output')))
    assert result.exit_code != 0
    assert 'cannot be created on this platform' in cli_error(result)
    assert not (tmp_path / 'output').exists()


@pytest.mark.parametrize(('windows', 'creatable', 'expected'), ((False, False, True), (True, True, True), (True, False, False)))
def test_symlinks_supported(monkeypatch: pytest.MonkeyPatch, windows: bool, creatable: bool, expected: bool) -> None:
    '''Symbolic links MUST be used on POSIX systems, and on Windows only when the process can create them.'''
    monkeypatch.setattr(fs_module, '_windows', lambda: windows)
    monkeypatch.setattr(fs_module, '_windows_symlinks', lambda: creatable)
    assert fs_module._symlinks_supported() is expected


def test_windows_symlinks_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The Windows probe MUST report whether a symbolic link can be created.'''
    fs_module._windows_symlinks.cache_clear()
    try:
        assert fs_module._windows_symlinks() is True

        def refuse(*args: object, **kwargs: object) -> None:
            raise OSError('A required privilege is not held by the client')

        fs_module._windows_symlinks.cache_clear()
        monkeypatch.setattr(fs_module.os, 'symlink', refuse)
        assert fs_module._windows_symlinks() is False
    finally:
        fs_module._windows_symlinks.cache_clear()


def test_cp_windows_directory_links(linked: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''On Windows, links that refer to a directory MUST be created as directory links, and the others as file links.'''
    require_symlinks(tmp_path, follow=False)
    created: dict[str, bool] = {}
    symlink_to = Path.symlink_to

    def record(self: Path, target: str, target_is_directory: bool = False) -> None:
        created[self.name] = target_is_directory
        symlink_to(self, target, target_is_directory)

    monkeypatch.setattr(fs_module, '_windows', lambda: True)
    monkeypatch.setattr(fs_module, '_windows_symlinks', lambda: True)
    monkeypatch.setattr(Path, 'symlink_to', record)
    result = CliRunner().invoke(fs_module.FS, ('cp', '--symlinks', 'link', str(linked), 'fs0', str(tmp_path / 'output')))
    assert result.exit_code == 0, result.output
    assert created['dirlink'] is True
    assert (created['rel'], created['dangling'], created['loop']) == (False, False, False)


@pytest.fixture
def mounts(monkeypatch: pytest.MonkeyPatch) -> list[tuple[object, Path, Path, str]]:
    '''Record mounts instead of performing them.'''
    calls: list[tuple[object, Path, Path, str]] = []
    monkeypatch.setattr(fs_module, 'mount_rom', lambda rom, romfile, mountpoint, *, symlinks: calls.append((rom, romfile, mountpoint, symlinks)))
    return calls


@pytest.mark.parametrize('options, supported, symlinks', (
    ((), True, 'link'), ((), False, 'resolve'), (('--symlinks', 'contents'), False, 'contents'), (('--symlinks', 'link'), True, 'link'),
    (('--symlinks', 'resolve'), True, 'resolve'),
))
def test_mount(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
               mounts: list[tuple[object, Path, Path, str]], options: tuple[str, ...], supported: bool, symlinks: str) -> None:
    '''Mount MUST mount the loaded ROM at the mount point, presenting symbolic links as selected.'''
    monkeypatch.setattr(fs_module, '_mount_symlinks_supported', lambda: supported)
    result = CliRunner().invoke(fs_module.FS, ('mount', *options, str(rom[0]), str(tmp_path)))
    assert result.exit_code == 0, result.output
    [(loaded, romfile, mountpoint, mode)] = mounts
    assert (romfile, mountpoint, mode) == (rom[0], tmp_path, symlinks)
    assert isinstance(loaded, dict) and loaded['fs0'] is rom[1]['fs0']


@pytest.mark.parametrize(('windows', 'creatable', 'expected'), ((False, True, True), (False, False, False), (True, True, False)))
def test_mount_symlinks_supported(monkeypatch: pytest.MonkeyPatch, windows: bool, creatable: bool, expected: bool) -> None:
    '''Mounts MUST present symbolic links only where they can be created and the mount backend supports them, which
       the Dokany backend on Windows does not.'''
    monkeypatch.setattr(fs_module, '_windows', lambda: windows)
    monkeypatch.setattr(fs_module, '_symlinks_supported', lambda: creatable)
    assert fs_module._mount_symlinks_supported() is expected


def test_mount_options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mounts: list[tuple[object, Path, Path, str]]) -> None:
    '''Mount MUST accept the same ROM-loading options as the other filesystem commands.'''
    calls: list[tuple[object, ...]] = []

    def get_rom(*args: object, **kwargs: object) -> dict[str, ROMFSImage]:
        calls.append(args[1:])
        return {}

    monkeypatch.setattr(fs_module, 'get_rom', get_rom)
    romfile, patch = tmp_path / 'image.rom', tmp_path / 'fix.ips'
    romfile.touch()
    patch.touch()
    result = CliRunner().invoke(CLI, (
        'rom', 'fs', 'mount', '--format', 'nds', '--patch', str(patch), '--patch-format', 'ips', '--no-autopatch',
        '--exclude-rom-formats', 'gba', '--exclude-patch-formats', 'bps', '--exclude-container-formats', 'zip', str(romfile), str(tmp_path),
    ))
    assert result.exit_code == 0, result.output
    assert calls == [(romfile, 'nds', 'ips', (patch,), False, ('gba',), ('bps',), ('zip',))]
    assert len(mounts) == 1


def test_mount_links_unsupported(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                 mounts: list[tuple[object, Path, Path, str]]) -> None:
    '''Presenting symbolic links MUST be an error where they are not supported.'''
    monkeypatch.setattr(fs_module, '_mount_symlinks_supported', lambda: False)
    result = CliRunner().invoke(fs_module.FS, ('mount', '--symlinks', 'link', str(rom[0]), str(tmp_path)))
    assert result.exit_code != 0
    assert 'Symbolic links cannot be presented on this platform' in cli_error(result)
    assert not mounts


@pytest.mark.parametrize('platform, mounted', (('posix', False), ('nt', True)))
def test_mount_point_not_directory(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                   mounts: list[tuple[object, Path, Path, str]], platform: str, mounted: bool) -> None:
    '''Mount points MUST be existing directories, except on Windows, where they may also be drive letters.'''
    # Replacing os.name itself would make pathlib unusable.
    monkeypatch.setattr(fs_module, 'os', SimpleNamespace(name=platform))
    result = CliRunner().invoke(fs_module.FS, ('mount', '--symlinks', 'resolve', str(rom[0]), str(tmp_path / 'missing')))
    assert (result.exit_code == 0) is mounted, result.output
    assert bool(mounts) is mounted
    if not mounted:
        assert 'Not a directory' in cli_error(result)


@pytest.mark.parametrize('platform, error, message', (
    ('posix', ImportError('mfusepy'), 'Mounting requires the mount extra of frit-frontend-cli'),
    ('posix', OSError('Unable to find libfuse'), 'FUSE is not available: Unable to find libfuse'),
    ('nt', FileNotFoundError('dokan2.dll'), 'Dokany 2.x is not available: dokan2.dll'),
    ('posix', RuntimeError(1), 'Failed to mount'),
))
def test_mount_errors(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str,
                      error: Exception, message: str) -> None:
    '''Missing mounting support and mount failures MUST be reported as errors.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr(fs_module, 'mount_rom', fail)
    # Replacing os.name itself would make pathlib unusable.
    monkeypatch.setattr(fs_module, 'os', SimpleNamespace(name=platform))
    result = CliRunner().invoke(fs_module.FS, ('mount', '--symlinks', 'resolve', str(rom[0]), str(tmp_path)))
    assert result.exit_code == 1
    assert message in cli_error(result)


@pytest.mark.parametrize('source', ('fs0/FILE', 'fs0/SUB', '/'))
def test_cp_missing_parents(rom: tuple[Path, dict[str, ROMFSImage]], tmp_path: Path, source: str) -> None:
    '''Missing parent directories of DESTINATION MUST be created.'''
    target = tmp_path / 'a' / 'b' / 'out'
    result = CliRunner().invoke(fs_module.FS, ('cp', str(rom[0]), source, str(target)))
    assert result.exit_code == 0, result.output
    assert target.exists()


def test_directory_rom(tmp_path: Path) -> None:
    '''Directory ROMs, such as arcade sets, MUST be accepted and show an empty virtual root.'''
    source = tmp_path / 'set'
    source.mkdir()
    for name in ('homebrew-p1.p1', '100-m1.m1', '100-c1.c1', '100-c2.c2', 'sm1.sm1'):
        (source / name).write_bytes(b'x')
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'fs', 'ls', str(source), '/'))
    assert result.exit_code == 0, result.output
    assert yaml.safe_load(result.output) == []
