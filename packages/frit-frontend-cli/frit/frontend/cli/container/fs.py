# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Commands for accessing the contents of containers.'''

from dataclasses import dataclass
from functools import partial
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING
lazy import errno
lazy import itertools
lazy import ntpath
lazy import os

lazy from io import UnsupportedOperation

import rich_click as click

lazy from frit.core.file.node import Archive, CompressedFile
lazy from frit.core.util import write_all

from .util import CONTAINER_ID_TYPE, EXCLUDE_CONTAINER_FORMATS, get_container
from ..util import progress_option
lazy from ..rom.mount import mount_tree
lazy from ..rom.mount._tree import DEFAULT_DIRECTORY_MODE, DEFAULT_FILE_MODE, Attributes, Kind
lazy from ..util import copy_progress, emit_output, new_output, processing_status

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from typing import Final, Self

    from frit.core.file.node import Container
    from frit.core.types.file import ROBinaryFile


@dataclass(frozen=True, slots=True, kw_only=True)
class File:
    '''A file whose uncompressed contents can be opened independently.'''

    opener: Callable[[], ROBinaryFile]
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


def _root(container: Container) -> Directory:
    '''Build a directory tree without opening member data.'''
    if isinstance(container, CompressedFile):
        return {container.file_name or container.name: File(opener=lambda: container.open('r'), recorded_size=container.recorded_size)}
    if not isinstance(container, Archive):
        raise click.ClickException(f'Cannot access the contents of {container.path}')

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


def _resolve(root: Directory, path: str) -> tuple[str, Entry]:
    '''Resolve a POSIX path beneath the container root.'''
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


def _describe(name: str, entry: Entry) -> dict[str, str]:
    return {'name': name, 'type': 'file' if isinstance(entry, File) else 'directory'}


def _host_name(name: str) -> bool:
    return Path(name).name == name and (os.name != 'nt' or not ntpath.isreserved(name))


def _plan(name: str, entry: Entry, destination: Path) -> dict[Path, Entry]:
    '''Validate a copy without creating any directories or files, returning each target and its source in creation order.'''
    if name != '/' and not _host_name(name):
        raise ValueError(f'Unsafe container entry name: {name!r}')
    if destination.is_symlink() or destination.is_junction():
        raise ValueError(f'Output is a link: {destination}')
    if name != '/' and destination.is_dir():
        destination /= name

    plan: dict[Path, Entry] = {}

    def visit(source: Entry, target: Path) -> None:
        if target.is_symlink() or target.is_junction():
            raise ValueError(f'Output is a link: {target}')
        if target in plan or (isinstance(source, File) and target.exists()):
            raise ValueError(f'Output already exists: {target}')
        if target.exists() and not target.is_dir():
            raise ValueError(f'Not a directory: {target}')
        plan[target] = source
        if isinstance(source, dict):
            for child_name, child in source.items():
                if not _host_name(child_name):
                    raise ValueError(f'Unsafe container entry name: {child_name!r}')
                visit(child, target / child_name)

    visit(entry, destination)
    return plan


def _copy(plan: dict[Path, Entry]) -> None:
    '''Create the directories and files of a validated copy, showing the uncompressed bytes copied when show_progress() allows it.'''
    files = tuple(source for source in plan.values() if isinstance(source, File))
    # The first target is the destination itself.
    next(iter(plan)).parent.mkdir(parents=True, exist_ok=True)
    with copy_progress('Copying', lambda: sum(source.size() for source in files)) as progress:
        for target, source in plan.items():
            if isinstance(source, File):
                with source.opener() as stream, new_output(target) as output:
                    while data := stream.read(1024 * 1024):
                        write_all(output, data)
                        if progress is not None:
                            progress(len(data))
            else:
                target.mkdir(exist_ok=True)


class ContainerTree:
    '''Read-only mount view of a container, with synchronized, independently opened file handles.'''

    __slots__ = ('_root', '_time', '_handles', '_lock', '_counter', '_sizes')

    def __init__(self: Self, root: Directory, modified: int) -> None:
        self._root = root
        self._time = modified
        self._handles: dict[int, ROBinaryFile] = {}
        self._sizes: dict[File, int] = {}
        self._lock = Lock()
        self._counter = itertools.count(1)

    def lookup(self: Self, components: Sequence[str]) -> Entry:
        entry: Entry = self._root
        for component in components:
            if isinstance(entry, File):
                raise NotADirectoryError(errno.ENOTDIR, 'Not a directory')
            name = component
            if name not in entry and os.name == 'nt':
                name = next((key for key in entry if key.casefold() == component.casefold()), component)
            if name not in entry or not _host_name(name):
                raise FileNotFoundError(errno.ENOENT, f'No such container path: {component}')
            entry = entry[name]
        return entry

    def entries(self: Self, entry: Entry) -> Iterator[tuple[str, Entry]]:
        if isinstance(entry, File):
            raise NotADirectoryError(errno.ENOTDIR, 'Not a directory')
        return ((name, child) for name, child in entry.items() if _host_name(name))

    def kind(self: Self, entry: Entry) -> Kind:
        return Kind.FILE if isinstance(entry, File) else Kind.DIRECTORY

    def attributes(self: Self, entry: Entry) -> Attributes:
        if isinstance(entry, File):
            mode = DEFAULT_FILE_MODE
            with self._lock:
                size = self._sizes.get(entry)
            if size is None:
                size = entry.size()
                with self._lock:
                    self._sizes[entry] = size
        else:
            mode = DEFAULT_DIRECTORY_MODE
            size = 0
        return Attributes(kind=self.kind(entry), size=size, mode=mode, modified=self._time,
                          accessed=self._time, changed=self._time, created=None)

    def readlink(self: Self, entry: Entry) -> str:
        raise OSError(errno.EINVAL, 'Not a symbolic link')

    def open(self: Self, entry: Entry) -> int:
        if not isinstance(entry, File):
            raise IsADirectoryError(errno.EISDIR, 'Is a directory')
        stream = entry.opener()
        with self._lock:
            handle = next(self._counter)
            self._handles[handle] = stream
        return handle

    def read(self: Self, handle: int, offset: int, size: int) -> bytes:
        with self._lock:
            stream = self._handles.get(handle)
            if stream is None:
                raise OSError(errno.EBADF, 'Bad file descriptor')
            stream.seek(offset)
            return stream.read(size)

    def release(self: Self, handle: int) -> None:
        with self._lock:
            stream = self._handles.pop(handle, None)
        if stream is not None:
            stream.close()

    def close(self: Self) -> None:
        '''Release any handles left open when the mount backend exits.'''
        with self._lock:
            streams = tuple(self._handles.values())
            self._handles.clear()
        for stream in streams:
            stream.close()


def _container_options[F: Callable[..., None]](callback: F) -> F:
    '''Add the CONTAINERFILE argument and standard container format options.'''
    callback = click.argument('containerfile', type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path))(callback)
    callback = EXCLUDE_CONTAINER_FORMATS(callback)
    return click.option('--format', 'fmt', type=CONTAINER_ID_TYPE, help='Assume this container format.')(callback)


def _command(name: str, help_text: str) -> click.Command:
    @click.pass_context
    def run(
        ctx: click.Context, containerfile: Path, path: str, destination: Path | None = None,
        fmt: str | None = None, exclude_container_formats: tuple[str, ...] = (),
    ) -> None:
        container = get_container(ctx, containerfile, fmt, exclude_container_formats)
        result: dict[str, str | int | None] | list[dict[str, str]]
        try:
            with processing_status('Accessing Container Contents', quiet=name == 'cat'):
                entry_name, entry = _resolve(_root(container), path)
                if name == 'cp':
                    assert destination is not None
                    plan = _plan(entry_name, entry, destination)
                elif name == 'stat':
                    result = _describe(entry_name, entry) | {'size': entry.size() if isinstance(entry, File) else None}
                elif name == 'ls':
                    entries = entry.items() if isinstance(entry, dict) else ((entry_name, entry),)
                    result = [_describe(key, value) for key, value in entries]
                else:
                    if not isinstance(entry, File):
                        raise IsADirectoryError(f'Is a directory: {path}')
                    with entry.opener() as stream:
                        while data := stream.read(1024 * 1024):
                            click.echo(data, nl=False)
                    return
            if name == 'cp':
                _copy(plan)
                return
            emit_output(result)
        except click.ClickException:
            raise
        # Container backends can raise format-specific errors during decompression.
        except Exception as error:
            raise click.ClickException(str(error)) from error

    callback = _container_options(click.argument('path')(run))
    command = click.command(name=name, help=help_text)(progress_option()(callback) if name == 'cp' else callback)
    if name == 'cp':
        command.params.append(click.Argument(('destination',), type=click.Path(path_type=Path)))
    return command


@click.command(name='mount')
@_container_options
@click.argument('mountpoint', type=click.Path(file_okay=False, path_type=Path))
@click.pass_context
def _mount(
    ctx: click.Context, containerfile: Path, mountpoint: Path,
    fmt: str | None = None, exclude_container_formats: tuple[str, ...] = (),
) -> None:
    '''Mount the container read-only at MOUNTPOINT until unmounted or interrupted.

       Uses FUSE on UNIX-like systems, which requires the mount extra, and
       Dokany 2.x on Windows, where MOUNTPOINT is a drive letter or an empty
       NTFS directory.'''
    if os.name != 'nt' and not mountpoint.is_dir():
        raise click.ClickException(f'Not a directory: {mountpoint}')
    container = get_container(ctx, containerfile, fmt, exclude_container_formats)
    try:
        status = containerfile.stat()
        with processing_status('Accessing Container Contents'):
            tree = ContainerTree(_root(container), status.st_mtime_ns)
        try:
            mount_tree(tree, containerfile, mountpoint, status)
        finally:
            tree.close()
    except ImportError as error:
        raise click.ClickException('Mounting requires the mount extra of frit-frontend-cli') from error
    except OSError as error:
        raise click.ClickException(f'{"Dokany 2.x" if os.name == "nt" else "FUSE"} is not available: {error}') from error
    except (RuntimeError, ValueError) as error:
        raise click.ClickException(f'Failed to mount {containerfile} at {mountpoint}: {error}') from error


LS: Final = _command('ls', 'List directory entries as name/type mappings, or list a file itself. Use / for the container root.')
STAT: Final = _command('stat', 'Report the entry type and uncompressed size. Directory sizes are null.')
CAT: Final = _command('cat', 'Write raw file bytes to stdout. Always ignores the selected output format. Directories are errors.')
CP: Final = _command('cp', 'Copy recursively to DESTINATION without overwriting existing files. Existing directories are merged. '
                           'Copying the container root copies its contents. Link destinations are rejected.')
MOUNT: Final = _mount
