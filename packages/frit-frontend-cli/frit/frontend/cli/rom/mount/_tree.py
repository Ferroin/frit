# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Platform-independent read-only view of a ROM's virtual filesystem root, shared by the FUSE and Dokany adapters.'''

import logging

from dataclasses import dataclass
from enum import Enum, unique
from threading import Lock
from typing import TYPE_CHECKING, Protocol
lazy import errno
lazy import itertools

lazy from datetime import datetime, timedelta, timezone

lazy from frit.core.rom.base import ROMFSDir, ROMFSFile
lazy from frit.core.rom.fs.access import follow_link, resolve_entries, symlink_target
lazy from frit.core.util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from typing import Final, Self

    from frit.core.rom.base import ROM
    from frit.core.rom.fs.access import Node, Stack

_LOGGER: Final = logging.getLogger(__name__)

#: Permission bits of entries without recorded POSIX permissions.
DEFAULT_DIRECTORY_MODE: Final = 0o555
DEFAULT_FILE_MODE: Final = 0o444
SYMLINK_MODE: Final = 0o777

#: Characters that cannot appear in a name in a path on any platform.
_UNSAFE_CHARACTERS: Final = frozenset('/\0')


@unique
class Kind(Enum):
    '''The type of a mounted entry.'''
    DIRECTORY = 'directory'
    FILE = 'file'
    SYMLINK = 'symlink'


@dataclass(frozen=True, slots=True, kw_only=True)
class Attributes:
    '''Attributes of a mounted entry. Timestamps are nanoseconds since the Unix epoch.'''
    kind: Kind
    size: int
    mode: int
    modified: int
    accessed: int
    changed: int
    created: int | None


class ReadOnlyTree[Entry](Protocol):
    '''Read-only filesystem operations used by both mount backends.'''
    __slots__ = ()

    def lookup(self: Self, components: Sequence[str]) -> Entry: ...
    def entries(self: Self, stack: Entry) -> Iterator[tuple[str, Entry]]: ...
    def kind(self: Self, stack: Entry) -> Kind: ...
    def attributes(self: Self, stack: Entry) -> Attributes: ...
    def readlink(self: Self, stack: Entry) -> str: ...
    def open(self: Self, stack: Entry) -> int: ...
    def read(self: Self, handle: int, offset: int, size: int) -> bytes: ...
    def release(self: Self, handle: int) -> None: ...


def timestamp_ns(value: object) -> int | None:
    '''Convert an ISO 8601 metadata timestamp to nanoseconds since the Unix epoch, or None if it is not valid.

       Local times without a timezone are taken to be in the local timezone of the
       host, and date-only values are taken to be at midnight.'''
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            moment = moment.astimezone()
        return (moment - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(microseconds=1) * 1000
    except (ValueError, OSError, OverflowError):
        return None


def link_target(stack: Stack) -> str:
    '''Rewrite the target of the symbolic link at the end of `stack` so that the host resolves it like frit does.

       Absolute targets are made relative to the directory containing the link, so
       that they start from the root of the filesystem containing it instead of the
       root of the host, and leading `..` components that would leave that
       filesystem are dropped, as `..` stops at its root. Later `..` components,
       such as those after a symbolic link in the target, are left unchanged.'''
    target = symlink_target(stack[-1][1])
    assert target is not None
    # The virtual root and the filesystem root precede the directories containing the link.
    depth = len(stack) - 3
    output = ['..'] * depth if target.startswith('/') else []
    level = 0 if target.startswith('/') else depth
    components = [component for component in target.split('/') if component]
    index = 0
    while index < len(components) and components[index] in ('.', '..'):
        if components[index] == '..' and level:
            level -= 1
            output.append('..')
        index += 1
    output.extend(components[index:])
    result = '/'.join(output)
    if not result:
        return '.'
    return f'{result}/' if target.endswith('/') and components[index:] else result


class MountTree:
    '''Read-only view of the virtual root of a ROM, as presented by `rom fs mount`.

       `symlinks` selects how symbolic links are presented: `link` presents them
       as symbolic links whose targets are rewritten by `link_target`, `contents`
       as regular files holding their recorded targets, and `resolve` as what they
       refer to, hiding dangling links and links that exceed the link limit.

       Names that cannot be represented on the host, such as names containing
       `/` or any of `unsafe` and the names `.` and `..`, are hidden. When
       `casefold` is set, names that do not match exactly are also looked up
       ignoring case, as Windows expects.

       Instances are safe to use from several threads at once.'''
    __slots__ = ('_root', '_symlinks', '_unsafe', '_casefold', '_default_time', '_handles', '_handles_lock', '_counter')

    def __init__(
        self: Self, rom: ROM, *, symlinks: str, default_time: int, unsafe: str = '', casefold: bool = False,
    ) -> None:
        if symlinks not in ('link', 'contents', 'resolve'):
            raise ValueError(f'Unknown symbolic link handling: {symlinks}')
        self._root = resolve_entries(rom, '/')
        self._symlinks = symlinks
        self._unsafe = _UNSAFE_CHARACTERS | frozenset(unsafe)
        self._casefold = casefold
        self._default_time = default_time
        self._handles: dict[int, ROMFSFile | bytes] = {}
        self._handles_lock = Lock()
        self._counter = itertools.count(1)

    def _safe(self: Self, name: str) -> bool:
        return bool(name) and name not in ('.', '..') and self._unsafe.isdisjoint(name)

    def _present(self: Self, stack: Stack) -> Stack:
        '''Return what is presented for the entry at the end of `stack`, raising FileNotFoundError if it is hidden.'''
        if self._symlinks != 'resolve' or symlink_target(stack[-1][1]) is None:
            return stack
        try:
            return follow_link(stack)
        except ValueError as error:
            raise FileNotFoundError(errno.ENOENT, str(error)) from error

    @staticmethod
    def _children(node: Node) -> Mapping[str, ROMFSDir | ROMFSFile]:
        if isinstance(node, ROMFSFile):
            raise NotADirectoryError(errno.ENOTDIR, 'Not a directory')
        return node.children if isinstance(node, ROMFSDir) else node

    def lookup(self: Self, components: Sequence[str]) -> Stack:
        '''Find the entry at a path given as a sequence of names below the virtual root.

           Raises FileNotFoundError if it is missing or hidden, and NotADirectoryError
           if a component other than the last is not a directory.'''
        stack = self._root
        for component in components:
            children = self._children(stack[-1][1])
            name = component if component in children else None
            if name is None and self._casefold:
                folded = component.casefold()
                name = next((key for key in children if key.casefold() == folded), None)
            if name is None or not self._safe(name):
                raise FileNotFoundError(errno.ENOENT, f'No such ROM path: {component}')
            stack = self._present([*stack, (name, children[name])])
        return stack

    def entries(self: Self, stack: Stack) -> Iterator[tuple[str, Stack]]:
        '''Yield the name and presented entry of each visible child of the directory at the end of `stack`.'''
        for name, child in self._children(stack[-1][1]).items():
            if not self._safe(name):
                _LOGGER.debug('Hiding ROM entry with an unsafe name: %r', name)
                continue
            try:
                yield name, self._present([*stack, (name, child)])
            except FileNotFoundError:
                continue

    def kind(self: Self, stack: Stack) -> Kind:
        '''Report the kind of the presented entry at the end of `stack`.'''
        entry = stack[-1][1]
        if not isinstance(entry, ROMFSFile):
            return Kind.DIRECTORY
        return Kind.SYMLINK if self._symlinks == 'link' and symlink_target(entry) is not None else Kind.FILE

    def _contents(self: Self, stack: Stack) -> ROMFSFile | bytes:
        entry = stack[-1][1]
        target = symlink_target(entry)
        if target is not None:
            return target.encode('utf-8', 'surrogateescape')
        if not isinstance(entry, ROMFSFile):
            raise IsADirectoryError(errno.EISDIR, 'Is a directory')
        return entry

    def attributes(self: Self, stack: Stack) -> Attributes:
        '''Report the attributes of the presented entry at the end of `stack`.'''
        entry = stack[-1][1]
        kind = self.kind(stack)
        metadata = entry.metadata if isinstance(entry, (ROMFSDir, ROMFSFile)) else {}
        if kind is Kind.SYMLINK:
            size = len(self.readlink(stack).encode('utf-8', 'surrogateescape'))
            mode = SYMLINK_MODE
        else:
            recorded = metadata.get('mode')
            default = DEFAULT_DIRECTORY_MODE if kind is Kind.DIRECTORY else DEFAULT_FILE_MODE
            mode = recorded & 0o555 if isinstance(recorded, int) else default
            if kind is Kind.DIRECTORY:
                size = 0
            else:
                contents = self._contents(stack)
                size = len(contents) if isinstance(contents, bytes) else contents.size
        modified = timestamp_ns(metadata.get('modified'))
        if modified is None:
            modified = timestamp_ns(metadata.get('recorded'))
        if modified is None:
            modified = self._default_time
        accessed = timestamp_ns(metadata.get('accessed'))
        changed = timestamp_ns(metadata.get('changed'))
        return Attributes(
            kind=kind, size=size, mode=mode, modified=modified, accessed=modified if accessed is None else accessed,
            changed=modified if changed is None else changed, created=timestamp_ns(metadata.get('created')),
        )

    def readlink(self: Self, stack: Stack) -> str:
        '''Return the rewritten target of the presented symbolic link at the end of `stack`.'''
        if self.kind(stack) is not Kind.SYMLINK:
            raise OSError(errno.EINVAL, 'Not a symbolic link')
        return link_target(stack)

    def open(self: Self, stack: Stack) -> int:
        '''Open the presented file at the end of `stack` for reading, returning a nonzero handle.'''
        contents = self._contents(stack)
        with self._handles_lock:
            handle = next(self._counter)
            self._handles[handle] = contents
        return handle

    def read(self: Self, handle: int, offset: int, size: int) -> bytes:
        '''Read up to `size` bytes at `offset` from an open file, raising OSError with EBADF for unknown handles.'''
        with self._handles_lock:
            contents = self._handles.get(handle)
        if contents is None:
            raise OSError(errno.EBADF, 'Bad file descriptor')
        if isinstance(contents, bytes):
            return contents[offset:offset + size]
        # The file is shared with every other handle open on it, so seeking and reading are serialized.
        with stream_lock(contents):
            contents.seek(offset)
            return contents.read(size)

    def release(self: Self, handle: int) -> None:
        '''Close an open file. Unknown handles are ignored.'''
        with self._handles_lock:
            self._handles.pop(handle, None)
