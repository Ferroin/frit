# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Commands for accessing filesystems embedded in ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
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

from pathlib import Path
from typing import TYPE_CHECKING

import click

from frit.core.rom.base import ROMFSDir, ROMFSFile
from frit.core.rom.fs.access import list_entries, resolve_path as _resolve, stat_entry
from frit.core.types.exceptions import FRITException

from .util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom
from .._group import Group
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..util import autopatch_option, dump_yaml, emit_output, new_output

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Final


def _copy(name: str, node: ROMFSDir | ROMFSFile | Mapping[str, ROMFSDir], destination: Path) -> None:
    '''Plan a recursive copy, rejecting collisions and unsafe names before writing.'''
    if name != '/' and destination.is_dir() and not destination.is_symlink():
        destination /= name
    directories: list[Path] = []
    files: list[tuple[ROMFSFile, Path]] = []

    def visit(entry: ROMFSDir | ROMFSFile | Mapping[str, ROMFSDir], target: Path) -> None:
        if target.is_symlink():
            raise click.ClickException(f'Output is a symbolic link: {target}')
        if isinstance(entry, ROMFSFile):
            if target.exists():
                raise click.ClickException(f'Output already exists: {target}')
            files.append((entry, target))
            return
        if target.exists() and not target.is_dir():
            raise click.ClickException(f'Not a directory: {target}')
        directories.append(target)
        children = entry.children if isinstance(entry, ROMFSDir) else entry
        for child_name, child in children.items():
            if not child_name or child_name in ('.', '..') or Path(child_name).name != child_name or '\0' in child_name:
                raise click.ClickException(f'Unsafe ROM entry name: {child_name!r}')
            visit(child, target / child_name)

    visit(node, destination)
    for directory in directories:
        directory.mkdir(exist_ok=True)
    for source, target in files:
        with new_output(target) as output:
            source.seek(0)
            while data := source.read(1024 * 1024):
                output.write(data)


def _command(name: str, help_text: str) -> click.Command:
    '''Build a filesystem command with the standard ROM-loading options.'''
    @click.pass_context
    def run(
        ctx: click.Context, romfile: Path, path: str, destination: Path | None = None,
        fmt: str | None = None, patch: Sequence[Path] = (), pfmt: str | None = None,
        autopatch: bool = True, exclude_rom_formats: Sequence[str] = (),
        exclude_patch_formats: Sequence[str] = (), exclude_container_formats: Sequence[str] = (),
    ) -> None:
        rom = get_rom(ctx, romfile, fmt, pfmt, patch, autopatch,
                      exclude_rom_formats, exclude_patch_formats, exclude_container_formats)
        try:
            entry_name, entry = _resolve(rom, path)
            if name == 'cp':
                assert destination is not None
                _copy(entry_name, entry, destination)
            elif name == 'cat':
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
        _command('ls', 'List entries as name/type mappings. A file path lists the file itself.'),
        _command('stat', 'Report entry metadata, including recorded timestamps. Unknown directory sizes are null.'),
        _command('cat', 'Dump raw file bytes to stdout. Always ignores the selected output format. Directories are errors.'),
        _command('cp', 'Copy to DESTINATION recursively, like cp -R. Existing files cause an error and are never overwritten. '
                       'Existing directories are merged. Copying the virtual root copies its contents. Symbolic link destinations are rejected.'),
    ),
)
