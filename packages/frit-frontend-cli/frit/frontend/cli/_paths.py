# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CLI input paths that can refer to archive members.'''

from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import os

import rich_click as click

lazy from frit.core.file import open_file
lazy from frit.core.file.node import Archive, ArchiveMemberDirectory, ArchiveMemberFile, get_node
lazy from frit.core.types.exceptions import FRITException

if TYPE_CHECKING:
    from os import PathLike
    from typing import Self

    from frit.core.file import FileObjectInfo
    from frit.core.types.file import ROBinaryFile


def split_container_path(value: str) -> tuple[Path, str]:
    '''Split a CLI path at its on-disk container, preserving hashes in file and member names.'''
    path = Path(value)
    if path.exists():
        return path, '/'
    for parent in path.parents:
        if parent.is_file():
            return parent, path.relative_to(parent).as_posix()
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
        if path.exists() and (self.file_okay or not path.is_file()):
            return cast(Path, super().convert(value, param, ctx))

        container, member = split_container_path(os.fspath(value))
        if not container.is_file():
            return cast(Path, super().convert(value, param, ctx))

        if not os.access(container, os.R_OK):
            self.fail(f'Container {str(container)!r} is not readable.', param, ctx)

        relative = Path(member.lstrip('/'))
        if relative.anchor or '..' in relative.parts:
            self.fail(f'Invalid archive member path {member!r}.', param, ctx)

        try:
            candidate = container / relative
            node = get_node(candidate)
        except (FRITException, OSError, ValueError) as error:
            self.fail(f'Cannot access {str(path)!r}: {error}', param, ctx)

        if self.file_okay and isinstance(node, ArchiveMemberFile):
            return candidate
        if self.dir_okay and isinstance(node, (ArchiveMemberDirectory, Archive)):
            return candidate
        return cast(Path, super().convert(value, param, ctx))


def patch_input(path: Path, ctx: click.Context) -> Path | FileObjectInfo:
    '''Supply an open stream for a patch stored in an archive.'''
    return path if path.is_file() else ctx.with_resource(open_file(path, autopatch=False))


def open_raw_input(path: Path) -> ROBinaryFile:
    '''Open raw input bytes, including the uncompressed bytes of an archive member.'''
    if path.is_file():
        return path.open('rb')
    return get_node(path, ArchiveMemberFile).open('r')
