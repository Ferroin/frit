# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Directory trees of the contents of containers, shared by the frontends.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import os

lazy from functools import partial
lazy from io import UnsupportedOperation

lazy from frit.core.file.node import Archive, CompressedFile

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.core.file.node import Container
    from frit.core.types.file import ROBinaryFile

__all__: Final = (
    'Directory',
    'Entry',
    'File',
    'UnsupportedContainerError',
    'container_tree',
    'resolve_entry',
)


class UnsupportedContainerError(Exception):
    '''Raised when the contents of a container cannot be presented as a directory tree.'''
    __slots__ = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class File:
    '''A file whose uncompressed contents can be opened independently.'''

    opener: Callable[[], AbstractContextManager[ROBinaryFile]]
    '''Returns a context manager providing a new stream of the contents.'''
    recorded_size: Callable[[], int | None] | None = None
    '''Returns the size recorded by the container format, or None if it does not record one.'''

    def size(self: Self) -> int:
        '''Measure the uncompressed size, including for streams without end-relative seeks.

           The size recorded by the container format is used when there is
           one, so that the data does not have to be decompressed.'''
        if self.recorded_size is not None and (recorded := self.recorded_size()) is not None:
            return recorded

        with self.opener() as stream:
            try:
                return stream.seek(0, os.SEEK_END)
            except (UnsupportedOperation, NotImplementedError):
                return sum(map(len, iter(lambda: stream.read(1024 * 1024), b'')))


type Directory = dict[str, Directory | File]
type Entry = Directory | File


def container_tree(container: Container) -> Directory:
    '''Build the directory tree of the contents of `container` without opening member data.

       Raises UnsupportedContainerError if the container is neither an
       archive nor a compressed file, and ValueError if archive paths
       conflict.'''
    if isinstance(container, CompressedFile):
        return {container.file_name or container.name: File(opener=lambda: container.open('r'), recorded_size=container.recorded_size)}
    if not isinstance(container, Archive):
        raise UnsupportedContainerError(f'Cannot access the contents of {container.path}')

    root: Directory = {}
    for member in container.members:
        path = member.replace(os.sep, '/')
        parts = tuple(part for part in path.split('/') if part and part != '.')
        if path.startswith('/') or not parts or '..' in parts or '\0' in path:
            continue
        is_directory = path.endswith('/')
        directory = root
        for part in parts if is_directory else parts[:-1]:
            child = directory.setdefault(part, {})
            if isinstance(child, File):
                raise ValueError(f'Conflicting archive paths: {member}')
            directory = child
        if not is_directory:
            if parts[-1] in directory and isinstance(directory[parts[-1]], dict):
                raise ValueError(f'Conflicting archive paths: {member}')
            directory[parts[-1]] = File(
                opener=partial(container.open_member, member),
                recorded_size=partial(container.member_recorded_size, member),
            )
    return root


def resolve_entry(root: Directory, path: str) -> tuple[str, Entry]:
    '''Resolve a POSIX path beneath `root`, returning the name and the entry it names.'''
    entries: list[tuple[str, Entry]] = [('/', root)]
    for component in path.split('/'):
        if not component:
            continue
        name, entry = entries[-1]
        if isinstance(entry, File):
            raise NotADirectoryError(f'Not a directory: {name}')
        if component == '..':
            if len(entries) == 1:
                raise ValueError('Path escapes the container root')
            entries.pop()
        elif component != '.':
            if component not in entry:
                raise FileNotFoundError(f'No such container path: {path}')
            entries.append((component, entry[component]))
    if path.endswith('/') and isinstance(entries[-1][1], File):
        raise NotADirectoryError(f'Not a directory: {path}')
    return entries[-1]
