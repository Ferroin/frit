# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Commands for accessing filesystems embedded in ROMs.'''

import logging

from functools import cache
from typing import TYPE_CHECKING
lazy import os
lazy import sys

lazy from pathlib import Path

lazy import rich_click as click

lazy from frit.core.rom.base import ROMFSDir, ROMFSFile
lazy from frit.core.rom.fs.access import follow_link, list_entries, resolve_entries, stat_entry, symlink_target
lazy from frit.core.types.exceptions import FRITException

from .._group import Group
from .._paths import ArchivePath
from ..util import progress_option
lazy from .mount import mount_rom
lazy from .util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom
lazy from ..container.util import EXCLUDE_CONTAINER_FORMATS
lazy from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
lazy from ..util import autopatch_option, copy_progress, emit_output, log_message, new_output, processing_status

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import Final

    from frit.core.rom.fs.access import Stack

_LOGGER: Final = logging.getLogger(__name__)


def _windows() -> bool:
    '''Report whether frit is running on Windows.'''
    return os.name == 'nt'


@cache
def _windows_symlinks() -> bool:
    '''Report whether this process can create symbolic links on Windows, which needs Developer Mode or a privilege.'''
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(prefix='.frit-') as directory:
        try:
            os.symlink('target', os.path.join(directory, 'link'))
        except OSError:
            return False
    return True


def _symlinks_supported() -> bool:
    '''Report whether symbolic links can be created.'''
    return hasattr(os, 'symlink') and (not _windows() or _windows_symlinks())


def _mount_symlinks_supported() -> bool:
    '''Report whether mounts can present symbolic links. The Dokany backend used on Windows cannot.'''
    return not _windows() and _symlinks_supported()


def _link_to_directory(path: Stack) -> bool:
    '''Report whether the symbolic link at the end of `path` refers to a directory, which Windows links must record.'''
    try:
        return not isinstance(follow_link(path)[-1][1], ROMFSFile)
    except ValueError:
        return False


type _Plan = tuple[Sequence[Path], Sequence[tuple[ROMFSFile | bytes, Path]], Sequence[tuple[str, Path, bool]]]


def _plan(stack: Stack, destination: Path, symlinks: str) -> _Plan:
    '''Plan a recursive copy, rejecting collisions and unsafe names before writing.

       Returns the directories, the files with their contents, and the
       symbolic links with their targets and whether they refer to a
       directory to create, in creation order.

       `symlinks` selects how symbolic links are copied: `link` creates them, `contents`
       writes their targets as file contents, and `resolve` copies what they refer to,
       skipping dangling links and links to a directory being copied with a warning.'''
    if symlinks == 'auto':
        symlinks = 'link' if _symlinks_supported() else 'resolve'
    elif symlinks == 'link' and not _symlinks_supported():
        raise click.ClickException('Symbolic links cannot be created on this platform')
    name = stack[-1][0]
    if name != '/' and destination.is_dir() and not destination.is_symlink():
        destination /= name
    directories: list[Path] = []
    files: list[tuple[ROMFSFile | bytes, Path]] = []
    links: list[tuple[str, Path, bool]] = []

    def visit(path: Stack, target: Path, ancestors: frozenset[int]) -> None:
        if target.is_symlink():
            raise click.ClickException(f'Output is a symbolic link: {target}')
        link = symlink_target(path[-1][1])
        if link is not None and symlinks != 'resolve':
            if target.exists():
                raise click.ClickException(f'Output already exists: {target}')
            if symlinks == 'link':
                links.append((link, target, _windows() and _link_to_directory(path)))
            else:
                files.append((link.encode('utf-8', 'surrogateescape'), target))
            return
        if link is not None:
            try:
                path = follow_link(path)
            except ValueError as error:
                log_message(_LOGGER, logging.WARNING, f'Skipping {target}: {error}')
                return
        entry = path[-1][1]
        if isinstance(entry, ROMFSFile):
            if target.exists():
                raise click.ClickException(f'Output already exists: {target}')
            files.append((entry, target))
            return
        if id(entry) in ancestors:
            log_message(_LOGGER, logging.WARNING, f'Skipping {target}: symbolic link to a directory being copied')
            return
        if target.exists() and not target.is_dir():
            raise click.ClickException(f'Not a directory: {target}')
        directories.append(target)
        children = entry.children if isinstance(entry, ROMFSDir) else entry
        for child_name, child in children.items():
            if not child_name or child_name in ('.', '..') or Path(child_name).name != child_name or '\0' in child_name:
                raise click.ClickException(f'Unsafe ROM entry name: {child_name!r}')
            visit([*path, (child_name, child)], target / child_name, ancestors | {id(entry)})

    visit(stack, destination, frozenset(id(entry) for _, entry in stack[:-1]))
    return directories, files, links


def _copy(plan: _Plan) -> None:
    '''Create a planned copy, showing the bytes of file contents copied when show_progress() allows it.'''
    directories, files, links = plan
    # Missing parent directories of the destination are created, as container cp does.
    first = next(iter((*directories, *(target for _, target in files), *(target for _, target, _ in links))), None)
    if first is not None:
        first.parent.mkdir(parents=True, exist_ok=True)
    for directory in directories:
        directory.mkdir(exist_ok=True)
    with copy_progress('Copying', lambda: sum(len(source) if isinstance(source, bytes) else source.size for source, _ in files)) as progress:
        for source, target in files:
            with new_output(target) as output:
                if isinstance(source, bytes):
                    output.write(source)
                    if progress is not None:
                        progress(len(source))
                    continue
                source.seek(0)
                while data := source.read(1024 * 1024):
                    output.write(data)
                    if progress is not None:
                        progress(len(data))
    for link, target, is_directory in links:
        # Windows does not resolve links whose targets use `/`, and needs to know whether they refer to a directory.
        target.symlink_to(link.replace('/', os.sep), target_is_directory=is_directory)


def _rom_options[F: Callable[..., None]](callback: F) -> F:
    '''Add the ROMFILE argument and the standard ROM-loading options to a command callback.'''
    callback = click.argument('romfile', type=ArchivePath(exists=True, dir_okay=True, readable=True, path_type=Path))(callback)
    callback = EXCLUDE_CONTAINER_FORMATS(EXCLUDE_PATCH_FORMATS(EXCLUDE_ROM_FORMATS(autopatch_option()(callback))))
    callback = click.option('--format', 'fmt', type=ROM_ID_TYPE, help='Assume this ROM format.')(callback)
    callback = click.option('--patch', '-p', multiple=True, type=ArchivePath(exists=True, dir_okay=False, path_type=Path),
                            help='Softpatch the ROM with this patch; may be repeated.')(callback)
    return click.option('--patch-format', 'pfmt', type=PATCH_ID_TYPE, help='Assume this patch format.')(callback)


def _command(name: str, help_text: str) -> click.Command:
    '''Build a filesystem command with the standard ROM-loading options.'''
    @click.pass_context
    def run(
        ctx: click.Context, romfile: Path, path: str, destination: Path | None = None, symlinks: str = 'resolve',
        fmt: str | None = None, patch: Sequence[Path] = (), pfmt: str | None = None,
        autopatch: bool = True, exclude_rom_formats: Sequence[str] = (),
        exclude_patch_formats: Sequence[str] = (), exclude_container_formats: Sequence[str] = (),
    ) -> None:
        quiet = name == 'cat'
        rom = get_rom(ctx, romfile, fmt, pfmt, patch, autopatch,
                      exclude_rom_formats, exclude_patch_formats, exclude_container_formats, quiet=quiet)
        try:
            with processing_status('Accessing ROM Filesystem', quiet=quiet):
                stack = resolve_entries(rom, path, follow=symlinks == 'resolve' and name != 'ls' and name != 'stat')
                entry_name, entry = stack[-1]
                if name == 'cp':
                    assert destination is not None
                    plan = _plan(stack, destination, symlinks)
                elif name != 'cat':
                    output = list_entries(entry_name, entry) if name == 'ls' else stat_entry(entry_name, entry)

            if name == 'cp':
                _copy(plan)
            elif name == 'cat':
                link = symlink_target(entry)
                if link is not None:
                    click.echo(link.encode('utf-8', 'surrogateescape'), nl=False)
                    return
                if not isinstance(entry, ROMFSFile):
                    raise click.ClickException(f'Is a directory: {path}')
                stdout = sys.stdout
                entry.seek(0)
                while data := entry.read(1024 * 1024):
                    click.echo(data, file=stdout, nl=False)
            else:
                emit_output(output)
        except (OSError, ValueError, FRITException, NotImplementedError) as error:
            raise click.ClickException(str(error)) from error

    callback = _rom_options(click.argument('path')(run))
    if name == 'cat':
        callback = click.option('--symlinks', type=click.Choice(('resolve', 'contents')), default='resolve', show_default=True,
                                help='Follow a final symbolic link, or output its target.')(callback)
    elif name == 'cp':
        callback = click.option('--symlinks', type=click.Choice(('auto', 'link', 'resolve', 'contents')), default='auto',
                                show_default=True,
                                help=('Create symbolic links (link), copy what they refer to (resolve), or write their targets '
                                      'as file contents (contents). auto uses link where symbolic links can be created, '
                                      'and resolve elsewhere.'))(progress_option()(callback))
    command = click.command(name=name, help=help_text)(callback)
    if name == 'cp':
        command.params.append(click.Argument(('destination',), type=click.Path(path_type=Path)))
    return command


def _mount(
    ctx: click.Context, romfile: Path, mountpoint: Path, symlinks: str = 'auto', fmt: str | None = None,
    patch: Sequence[Path] = (), pfmt: str | None = None, autopatch: bool = True, exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (), exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Mount the virtual root of a ROM until it is unmounted.'''
    if symlinks == 'auto':
        symlinks = 'link' if _mount_symlinks_supported() else 'resolve'
    elif symlinks == 'link' and not _mount_symlinks_supported():
        raise click.ClickException('Symbolic links cannot be presented on this platform')
    if os.name != 'nt' and not mountpoint.is_dir():
        raise click.ClickException(f'Not a directory: {mountpoint}')
    rom = get_rom(ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats)
    try:
        mount_rom(rom, romfile, mountpoint, symlinks=symlinks)
    except ImportError as error:
        raise click.ClickException('Mounting requires the mount extra of frit-frontend-cli') from error
    except OSError as error:
        raise click.ClickException(f'{"Dokany 2.x" if os.name == "nt" else "FUSE"} is not available: {error}') from error
    except RuntimeError as error:
        raise click.ClickException(f'Failed to mount {romfile} at {mountpoint}: {error}') from error


def _mount_command() -> click.Command:
    '''Build the mount command with the standard ROM-loading options.'''
    callback = click.option(
        '--symlinks', type=click.Choice(('auto', 'link', 'resolve', 'contents')), default='auto', show_default=True,
        help=('Present symbolic links as symbolic links (link), as what they refer to (resolve), or as files holding their '
              'targets (contents). auto uses link where symbolic links are supported, and resolve elsewhere.'),
    )(_rom_options(click.pass_context(_mount)))
    command = click.command(
        name='mount',
        help=('Mount the virtual root read-only at MOUNTPOINT until it is unmounted or interrupted. Uses FUSE on UNIX-like '
              'systems, which requires the mount extra, and Dokany 2.x on Windows, where MOUNTPOINT is a drive letter or '
              'an empty NTFS directory.'),
    )(callback)
    command.params.append(click.Argument(('mountpoint',), type=click.Path(file_okay=False, path_type=Path)))
    return command


FS: Final = Group(
    name='fs',
    help=('Access filesystems in a ROM. PATH uses POSIX separators, relative to a virtual root containing one directory '
          'for each named filesystem part. A leading / is accepted; . or / selects the virtual root.'),
    callback=lambda ctx: None,
    commands=(
        _command('ls', 'List entries as name/type mappings. A file path lists the file itself. A final symbolic link is not followed.'),
        _command('stat', 'Report entry metadata, including recorded timestamps. Unknown directory sizes are null. '
                         'A final symbolic link is not followed.'),
        _command('cat', 'Dump raw file bytes to stdout. Always ignores the selected output format. Directories are errors.'),
        _command('cp', 'Copy to DESTINATION recursively, like cp -R. Existing files cause an error and are never overwritten. '
                       'Existing directories are merged. Copying the virtual root copies its contents. Symbolic link destinations are rejected.'),
        _mount_command(),
    ),
)
