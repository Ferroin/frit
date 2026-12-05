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
lazy import json
lazy import ntpath

lazy from datetime import datetime, timedelta, timezone
lazy from io import BytesIO

from frit.core.rom.base import ROMFile, ROMFSFile
lazy from frit.core.rom.base import ROMFSDir, ROMFSImage
lazy from frit.core.rom.fs.access import follow_link, resolve_entries, symlink_target
lazy from frit.core.util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence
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
MAX_NAME_LENGTH: Final = 255
_REPORT_SUFFIX: Final = '.sanitized_paths.json'


class _PathReport(ROMFile, ROMFSFile):
    '''A read-only JSON file associated with the ROM filesystem it describes.'''
    __slots__ = ('_image',)

    def __init__(self: Self, image: ROMFSImage, name: str, paths: Mapping[str, str]) -> None:
        self._image = image
        super().__init__(file=BytesIO((json.dumps(paths, indent=2, sort_keys=True) + '\n').encode()), name=name)

    @property
    def fs_image(self: Self) -> ROMFSImage:
        return self._image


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

       The tree is scanned before mounting. Invalid characters are replaced with
       underscores, long components are shortened, and aliases that collide receive
       numeric suffixes. Each changed filesystem has a JSON report at the virtual
       root. Windows rules apply when `casefold` is set.

       Instances are safe to use from several threads at once. The name index is
       built during construction and read-only thereafter.'''
    __slots__ = (
        '_root', '_symlinks', '_unsafe', '_casefold', '_names', '_lookup_names', '_reports',
        '_default_time', '_handles', '_handles_lock', '_counter',
    )

    def __init__(
        self: Self, rom: ROM, *, symlinks: str, default_time: int, unsafe: str = '', casefold: bool = False,
        warn: Callable[[str], None] = _LOGGER.warning,
    ) -> None:
        if symlinks not in ('link', 'contents', 'resolve'):
            raise ValueError(f'Unknown symbolic link handling: {symlinks}')
        self._root = resolve_entries(rom, '/')
        self._symlinks = symlinks
        self._unsafe = _UNSAFE_CHARACTERS | frozenset(unsafe)
        self._casefold = casefold
        self._default_time = default_time
        self._names: dict[tuple[str, ...], dict[str, str]] = {}
        self._lookup_names: dict[tuple[str, ...], dict[str, str]] = {}
        self._reports: dict[str, _PathReport] = {}
        self._handles: dict[int, ROMFSFile | bytes] = {}
        self._handles_lock = Lock()
        self._counter = itertools.count(1)
        self._scan(warn)

    def _name_key(self: Self, name: str) -> str:
        return name.casefold() if self._casefold else name

    def _width(self: Self, character: str) -> int:
        return len(character.encode('utf-16-le')) // 2 if self._casefold else len(character.encode('utf-8', 'surrogateescape'))

    def _fit(self: Self, name: str, suffix: str = '') -> str:
        remaining = MAX_NAME_LENGTH - len(suffix)
        for index, character in enumerate(name):
            remaining -= self._width(character)
            if remaining < 0:
                prefix = name[:index]
                candidate = prefix + suffix
                if self._casefold and ntpath.isreserved(candidate):
                    stem = candidate.rstrip(' .')
                    candidate = stem + '_' * (len(candidate) - len(stem))
                    if ntpath.isreserved(candidate):
                        candidate = '_' + candidate[1:]
                return candidate
        return name + suffix

    def _sanitize(self: Self, name: str) -> str:
        output = []
        for character in name:
            if character in self._unsafe or (self._casefold and ord(character) < 32):
                output.append('_')
                continue
            try:
                self._width(character)
            except UnicodeEncodeError:
                output.append('_')
            else:
                output.append(character)
        result = ''.join(output)
        if self._casefold:
            stem = result.rstrip(' .')
            result = stem + '_' * (len(result) - len(stem))
            if ntpath.isreserved(result):
                result = '_' + result
        if result in ('', '.', '..'):
            result = '_' * max(1, len(result))
        return result

    def _claim(self: Self, name: str, used: set[str], ending: str = '') -> str:
        alias = self._fit(name, ending)
        for number in itertools.count(1):
            if self._name_key(alias) not in used:
                break
            alias = self._fit(name, f'_{number}{ending}')
        used.add(self._name_key(alias))
        return alias

    def _index(self: Self, path: tuple[str, ...], node: Node) -> dict[str, str]:
        sanitized = {name: self._sanitize(name) for name in self._children(node)}
        aliases = {}
        used: set[str] = set()
        # Reserve valid names first so renamed entries cannot shadow them.
        for name, candidate in sanitized.items():
            if name == candidate and name == self._fit(candidate) and self._name_key(name) not in used:
                aliases[name] = name
                used.add(self._name_key(name))
        for name, candidate in sanitized.items():
            if name not in aliases:
                aliases[name] = self._claim(candidate, used)
        self._names[path] = aliases
        self._lookup_names[path] = {self._name_key(alias): name for name, alias in aliases.items()}
        return aliases

    def _scan(self: Self, warn: Callable[[str], None]) -> None:
        root = self._root[-1][1]
        aliases = self._index((), root)
        used = {self._name_key(alias) for alias in aliases.values()}
        for name, image in self._children(root).items():
            alias = aliases[name]
            paths: dict[str, str] = {}
            pending: list[tuple[str, tuple[str, ...], ROMFSDir | ROMFSFile]] = [(f'/{alias}', (name,), image)]
            while pending:
                mounted, path, node = pending.pop()
                original = '/' + '/'.join(path)
                if mounted != original:
                    paths[mounted] = original
                if isinstance(node, ROMFSDir) and not isinstance(node, ROMFSFile):
                    child_names = self._index(path, node)
                    pending.extend((f'{mounted}/{child_names[key]}', (*path, key), child) for key, child in node.children.items())
            if paths:
                assert isinstance(image, ROMFSImage)
                name_report = self._claim(alias, used, _REPORT_SUFFIX)
                self._reports[self._name_key(name_report)] = _PathReport(image, name_report, paths)
                report_path = f'/{name_report}'
                warn(f'Sanitized paths in ROM filesystem {name!r}. See {report_path!r} for the original paths.')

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
        stack = self._root.copy()
        for component in components:
            node = stack[-1][1]
            children = self._children(node)
            key = self._name_key(component)
            path = tuple(name for name, _ in stack[1:])
            name = self._lookup_names[path].get(key)
            if name is not None:
                stack.append((name, children[name]))
                stack = self._present(stack)
                continue
            if not path and (report := self._reports.get(key)) is not None:
                stack.append((report.name, report))
                continue
            raise FileNotFoundError(errno.ENOENT, f'No such ROM path: {component}')
        return stack

    def entries(self: Self, stack: Stack) -> Iterator[tuple[str, Stack]]:
        '''Yield the name and presented entry of each visible child of the directory at the end of `stack`.'''
        children = self._children(stack[-1][1])
        path = tuple(name for name, _ in stack[1:])
        for name, child in children.items():
            try:
                yield self._names[path][name], self._present([*stack, (name, child)])
            except FileNotFoundError:
                continue
        if not path:
            for report in self._reports.values():
                yield report.name, [*stack, (report.name, report)]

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
        target = link_target(stack)
        original = stack[:-1]
        output: list[str] = []
        components = target.split('/')
        for index, component in enumerate(components):
            if component == '..':
                if len(original) <= 2:
                    continue
                original.pop()
            elif component not in ('', '.'):
                parent = original[-1][1]
                path = tuple(name for name, _ in original[1:])
                try:
                    child = self._children(parent)[component]
                except (NotADirectoryError, KeyError):
                    # This target already dangles in the source filesystem.
                    if isinstance(parent, ROMFSFile) or self._name_key(component) not in self._lookup_names[path]:
                        return '/'.join([*output, *components[index:]])
                    missing = self._claim(self._sanitize(component), set(self._lookup_names[path]))
                    return '/'.join([*output, missing, *components[index + 1:]])
                output.append(self._names[path][component])
                original.append((component, child))
                if index + 1 < len(components) and symlink_target(child) is not None:
                    try:
                        original = follow_link(original)
                    except ValueError:
                        return '/'.join([*output, *components[index + 1:]])
                continue
            output.append(component)
        return '/'.join(output) or '.'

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
