# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CLI input paths that can refer to archive members.'''

from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import os

import rich_click as click

lazy from frit.core.dat.write import portable_component
lazy from frit.core.file import open_file
lazy from frit.core.file.node import Archive, ArchiveMemberDirectory, ArchiveMemberFile, get_node, join_archive_member
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import open_shared

if TYPE_CHECKING:
    from os import PathLike
    from typing import Self

    from frit.core.file import FileObjectInfo
    from frit.core.types.file import ROBinaryFile


def split_container_path(value: str) -> tuple[Path, str]:
    '''Split a CLI path at its on-disk container, preserving hashes in file and member names.

       A trailing separator is kept on the member, so that it only names a directory, as it does with `#`.'''
    path = Path(value)
    if path.exists():
        return path, '/'
    trailing = '/' if value.endswith(('/', os.sep)) else ''
    for parent in path.parents:
        if parent.is_file():
            return parent, '/'.join(path.relative_to(parent).parts) + trailing
        if parent.is_dir():
            break
    offset = value.rfind('#')
    while offset != -1:
        container = Path(value[:offset])
        if container.is_file():
            return container, value[offset + 1:]
        offset = value.rfind('#', 0, offset)
    return path, '/'


class ArchivePath(click.Path):
    '''Validate existing input paths, including files and directories inside archives.'''

    __slots__ = ()

    def convert(self: Self, value: str | PathLike[str], param: click.Parameter | None, ctx: click.Context | None) -> Path:
        path = Path(value)
        # A file named with a trailing separator is an archive whose root is meant, which os.stat() rejects.
        root = os.fspath(value).endswith(('/', os.sep)) and path.is_file()
        if path.exists() and not root and (self.file_okay or not path.is_file()):
            return cast(Path, super().convert(value, param, ctx))

        container, member = split_container_path(os.fspath(value))
        if not container.is_file():
            return cast(Path, super().convert(value, param, ctx))

        if not os.access(container, os.R_OK):
            self.fail(f'Container {str(container)!r} is not readable.', param, ctx)

        candidate = join_archive_member(container, member.lstrip('/'))
        if not candidate.is_relative_to(container) or '..' in candidate.relative_to(container).parts:
            self.fail(f'Invalid archive member path {member!r}.', param, ctx)

        try:
            node = get_node(candidate)
        except (FRITException, OSError, ValueError) as error:
            self.fail(f'Cannot access {str(path)!r}: {error}', param, ctx)

        if self.file_okay and isinstance(node, ArchiveMemberFile) and not member.endswith('/'):
            return candidate
        if self.dir_okay and isinstance(node, (ArchiveMemberDirectory, Archive)):
            return candidate
        if root:
            self.fail(f'Archive root {str(path)!r} is a directory.', param, ctx)
        return cast(Path, super().convert(value, param, ctx))


def patch_input(path: Path, ctx: click.Context) -> Path | FileObjectInfo:
    '''Supply an open stream for a patch stored in an archive.'''
    return path if path.is_file() else ctx.with_resource(open_file(path, autopatch=False))


def output_stem(name: str, source: Path | None = None) -> str:
    '''Return the name, without an extension, of an output that is named after an input.

       The names of files on disk are kept, so that the output still matches
       them. Names in archives can hold anything, such as backslashes, which
       separate folders on Windows, so they are made safe for every platform.
       `name` counts as one of these if `source`, the path of the input, does
       not exist on disk, or is None.'''
    return name if source is not None and source.exists() else portable_component(name) or 'output'


def open_raw_input(path: Path) -> ROBinaryFile:
    '''Open raw input bytes, including the uncompressed bytes of an archive member.'''
    if path.is_file():
        return open_shared(path)
    return get_node(path, ArchiveMemberFile).open('r')
