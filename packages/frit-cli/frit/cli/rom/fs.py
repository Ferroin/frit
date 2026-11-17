# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Commands for accessing filesystems embedded in ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'logging',
    'os',
    'frit.cli._group',
    'frit.cli.container.util',
    'frit.cli.patch.util',
    'frit.cli.rom.util',
    'frit.cli.util',
    'frit.core.rom.base',
    'frit.core.rom.fs.access',
    'frit.core.types.exceptions',
    'pathlib',
    'typing',
)

import logging
import os

from pathlib import Path
from typing import TYPE_CHECKING

import click

from frit.core.rom.base import ROMFSDir, ROMFSFile
from frit.core.rom.fs.access import follow_link, list_entries, resolve_entries, stat_entry, symlink_target
from frit.core.types.exceptions import FRITException

from .util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom
from .._group import Group
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..util import autopatch_option, dump_yaml, emit_output, log_message, new_output

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

    from frit.core.rom.fs.access import Stack

_LOGGER: Final = logging.getLogger(__name__)


def _symlinks_supported() -> bool:
    '''Report whether symbolic links can be created. Windows requires a privilege for them, so they are not used there.'''
    return os.name != 'nt' and hasattr(os, 'symlink')


def _copy(stack: Stack, destination: Path, symlinks: str) -> None:
    '''Plan a recursive copy, rejecting collisions and unsafe names before writing.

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
    links: list[tuple[str, Path]] = []

    def visit(path: Stack, target: Path, ancestors: frozenset[int]) -> None:
        if target.is_symlink():
            raise click.ClickException(f'Output is a symbolic link: {target}')
        link = symlink_target(path[-1][1])
        if link is not None and symlinks != 'resolve':
            if target.exists():
                raise click.ClickException(f'Output already exists: {target}')
            if symlinks == 'link':
                links.append((link, target))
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
    for directory in directories:
        directory.mkdir(exist_ok=True)
    for source, target in files:
        with new_output(target) as output:
            if isinstance(source, bytes):
                output.write(source)
                continue
            source.seek(0)
            while data := source.read(1024 * 1024):
                output.write(data)
    for link, target in links:
        target.symlink_to(link)


def _command(name: str, help_text: str) -> click.Command:
    '''Build a filesystem command with the standard ROM-loading options.'''
    @click.pass_context
    def run(
        ctx: click.Context, romfile: Path, path: str, destination: Path | None = None, symlinks: str = 'resolve',
        fmt: str | None = None, patch: Sequence[Path] = (), pfmt: str | None = None,
        autopatch: bool = True, exclude_rom_formats: Sequence[str] = (),
        exclude_patch_formats: Sequence[str] = (), exclude_container_formats: Sequence[str] = (),
    ) -> None:
        rom = get_rom(ctx, romfile, fmt, pfmt, patch, autopatch,
                      exclude_rom_formats, exclude_patch_formats, exclude_container_formats)
        try:
            stack = resolve_entries(rom, path, follow=symlinks == 'resolve' and name != 'ls' and name != 'stat')
            entry_name, entry = stack[-1]
            if name == 'cp':
                assert destination is not None
                _copy(stack, destination, symlinks)
            elif name == 'cat':
                link = symlink_target(entry)
                if link is not None:
                    click.echo(link.encode('utf-8', 'surrogateescape'), nl=False)
                    return
                if not isinstance(entry, ROMFSFile):
                    raise click.ClickException(f'Is a directory: {path}')
                entry.seek(0)
                while data := entry.read(1024 * 1024):
                    click.echo(data, nl=False)
            elif name == 'ls':
                listing = list_entries(entry_name, entry)
                emit_output(listing, dump_yaml(listing))
            else:
                metadata = stat_entry(entry_name, entry)
                emit_output(metadata, dump_yaml(metadata))
        except (OSError, ValueError, FRITException, NotImplementedError) as error:
            raise click.ClickException(str(error)) from error

    callback = click.argument('path')(run)
    callback = click.argument('romfile', type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path))(callback)
    callback = EXCLUDE_CONTAINER_FORMATS(EXCLUDE_PATCH_FORMATS(EXCLUDE_ROM_FORMATS(autopatch_option()(callback))))
    callback = click.option('--format', 'fmt', type=ROM_ID_TYPE, help='Assume this ROM format.')(callback)
    callback = click.option('--patch', '-p', multiple=True, type=click.Path(exists=True, dir_okay=False, path_type=Path),
                            help='Softpatch the ROM with this patch; may be repeated.')(callback)
    callback = click.option('--patch-format', 'pfmt', type=PATCH_ID_TYPE, help='Assume this patch format.')(callback)
    if name == 'cat':
        callback = click.option('--symlinks', type=click.Choice(('resolve', 'contents')), default='resolve', show_default=True,
                                help='Follow a final symbolic link, or output its target.')(callback)
    elif name == 'cp':
        callback = click.option('--symlinks', type=click.Choice(('auto', 'link', 'resolve', 'contents')), default='auto',
                                show_default=True,
                                help=('Create symbolic links (link), copy what they refer to (resolve), or write their targets '
                                      'as file contents (contents). auto uses link where symbolic links can be created, '
                                      'and resolve elsewhere.'))(callback)
    command = click.command(name=name, help=help_text)(callback)
    if name == 'cp':
        command.params.append(click.Argument(('destination',), type=click.Path(path_type=Path)))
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
    ),
)
