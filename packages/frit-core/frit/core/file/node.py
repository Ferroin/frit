# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Path handling code for frit.

   This is largely a thin layer on top of the pathlib module from the
   standard library, intended to provide the required functionality for
   transparent handling of archives and compressed files.'''

import contextlib
import itertools
import logging
import re

from abc import ABC, abstractmethod
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar, Final, Literal, Protocol, Self, TypeVar, cast, overload
lazy import errno
lazy import os.path
lazy import stat
lazy import weakref

lazy from pathlib import Path
lazy from threading import Lock, RLock

from ..types.cache import Cache, KeyedLock
from ..types.format import FormatBase, FormatMatch, _FormatMeta
from ..types.info import InfoDict, ObjectInfo
lazy from .expansion import get_max_expanded_size
lazy from ..registry import CONTAINER_REGISTRY
lazy from ..types.exceptions import InvalidPath
lazy from ..util import (
    PathDependency,
    PathFingerprint,
    copy_file_data,
    new_output,
    open_shared,
    path_dependencies_unchanged,
    path_fingerprint,
    record_path_dependency,
    track_path_dependencies,
    track_read_errors,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator, Iterable, Iterator, Mapping, Sequence
    from contextlib import AbstractContextManager

    from . import FileObjectInfo
    from ..rom.hash import ContainerHash, RecordedDigest
    from ..types.file import ROBinary, ROBinaryFile, WRBinary, WRBinaryFile

_LOGGER: Final = logging.getLogger(__name__)

#: Finds the names of archive members that may differ from their path within the archive. These have empty, `.`, or `..`
#: components, or backslashes, which separate components on Windows.
_IRREGULAR_MEMBER: Final = re.compile(r'\\|(?:^|/)(?:/|\.\.?(?:/|$))')

_NODE_CACHE: Final[Cache[tuple[Path, frozenset[str], int | None], tuple[Node, PathFingerprint, frozenset[PathDependency]]]] = Cache(maxsize=4096)
_NODE_CACHE_KEYS: Final[KeyedLock[Path]] = KeyedLock()


@contextlib.contextmanager
def _node_lock(key: Path) -> Generator[None, None, None]:
    '''Hold the re-entrant construction lock for the node at the given path.'''
    with _NODE_CACHE_KEYS.hold(key):
        yield


class Node(ObjectInfo):
    '''Base class for filesystem objects in frit.core.file.node

       The Node class itself is intended to be a fallback for unknown
       filesystem object types. In most cases, users will be interacting
       with subclasses instead.

       Node instances should not be instantiated directly, but instead
       get_node() should be used, which selects the class for a path
       from its type and, for files, from the container formats
       registered in CONTAINER_REGISTRY that match it.

       Each node records the container formats that were excluded when it
       was looked up, as described for get_node(), and the nodes it
       returns, such as its parent or children, are looked up with the
       same exclusions.'''
    __slots__ = (
        '__path',
        '__skip_container_formats',
    )
    __match_args__ = (
        'path',
    )

    def __init__(
        self: Self,
        path: Path | str,
        /, *,
        skip_container_formats: Collection[str] = frozenset(),
    ) -> None:
        if isinstance(path, str):
            self.__path = Path(path)
        else:
            self.__path = path

        self.__skip_container_formats = frozenset(skip_container_formats)

    def __repr__(self: Self) -> str:
        return f'{__name__}.Node(path={self.__path})'

    def __str__(self: Self) -> str:
        return str(self.__path)

    def __bytes__(self: Self) -> bytes:
        return bytes(self.__path)

    def __fspath__(self: Self) -> str:
        return str(self.__path)

    def __hash__(self: Self) -> int:
        return hash(self.__path)

    def __eq__(self: Self, other: Any) -> bool:
        match other:
            case Node(p):
                return p == self.__path
            case Path():
                return other == self.__path

        return False

    def __gt__(self: Self, other: Any) -> bool:
        if isinstance(other, Node):
            return self.path > other.path

        return False

    def __ge__(self: Self, other: Any) -> bool:
        if isinstance(other, Node):
            return self.path >= other.path

        return False

    def __lt__(self: Self, other: Any) -> bool:
        if isinstance(other, Node):
            return self.path < other.path

        return False

    def __le__(self: Self, other: Any) -> bool:
        if isinstance(other, Node):
            return self.path <= other.path

        return False

    def __contains__(self: Self, other: Any) -> bool:
        '''Check whether a Node or Path is this node's path or lies beneath it.

           The check is purely lexical, as with Path.is_relative_to().'''
        match other:
            case Node(p):
                return p.is_relative_to(self.path)
            case Path():
                return other.is_relative_to(self.path)

        return False

    def __truediv__(self: Self, other: str | os.PathLike[str]) -> Node:
        return Node(self.__path / other)

    def __rtruediv__(self: Self, other: str | os.PathLike[str]) -> Node:
        return Node(other / self.__path)

    @property
    def info(self: Self) -> InfoDict:
        return {
            'path': self.path,
        }

    @property
    def path(self: Self) -> Path:
        '''The pathlib.Path object corresponding to this Node instance.'''
        return self.__path

    @property
    def name(self: Self) -> str:
        '''The base name of the Node instance.'''
        return self.__path.name

    @property
    def file_name(self: Self) -> str:
        '''The name of the node for the purpose of filename matching/inspection.'''
        return self.name

    @property
    def skip_container_formats(self: Self) -> frozenset[str]:
        '''The IDs and aliases of the container formats excluded when looking up this node and the nodes it returns.'''
        return self.__skip_container_formats

    @property
    def parent(self: Self) -> DirectoryBase:
        '''The parent of the current node.'''
        return cast(DirectoryBase, get_node(self.__path.parent, skip_container_formats=self.__skip_container_formats))


class DirectoryBase(Node, ABC):
    '''Base class for Node subclasses that are directory-like.'''
    __slots__ = ()

    @property
    @abstractmethod
    def children(self: Self) -> Sequence[Node]:
        '''Any children of this Node, computed on access.'''


class Directory(DirectoryBase):
    '''Node subclass for directories.'''
    __slots__ = ()

    @property
    def children(self: Self) -> Sequence[Node]:
        return tuple([
            get_node(x, skip_container_formats=self.skip_container_formats) for x in self.path.iterdir()
        ])


class FileBase(Node, ABC):
    '''Base class for Node subclasses that are file-like.'''
    __slots__ = ()

    def copy_to(self: Self, target: WRBinary) -> None:
        '''Copy the file data to a target file-like object.'''
        with self.open('r') as source:
            copy_file_data(source, target)

    def copy_from(self: Self, source: ROBinary) -> None:
        '''Copy the file data from a source file-like object.'''
        with self.open('w') as target:
            copy_file_data(source, target)

    def recorded_size(self: Self) -> int | None:
        '''Return the size of the data open('r') presents, as recorded by the file's format.

           This lets callers learn the size without reading the data,
           which for compressed data would otherwise require
           decompressing all of it. None is returned when the format does
           not record the size, or does not record it in a way that can be
           relied on, in which case the size has to be determined from the
           data itself. The default implementation returns None.

           The size is taken from metadata, such as an archive directory
           or a stream index, so for damaged files it may differ from the
           amount of data that can actually be read.'''
        return None

    @overload
    def open(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    @abstractmethod
    def open(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        '''Open the file as a file-like object.

           Only read-only or write-only modes are supported.'''


def _exists_error(path: Path) -> FileExistsError:
    '''Build the error raised when a destination path already exists.'''
    return FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(path))


class File(FileBase):
    '''Node subclass representing a regular file.'''
    __slots__ = ()

    @overload
    def open(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    def open(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        return open_shared(self.path) if mode == 'r' else self.path.open('wb')


type CreateFlagValue = bool | int | str
'''The type of the value of a flag accepted by WritableContainer.create().'''


@dataclass(kw_only=True, frozen=True, slots=True)
class CreateFlag:
    '''Describes a flag accepted by the create() method of a writable container format.

       If `choices` is not empty, the flag MUST be a string flag, and its
       value MUST be one of the strings in `choices`.'''
    type: type[bool] | type[int] | type[str]
    default: CreateFlagValue
    doc: str
    choices: tuple[str, ...] = ()


@dataclass(kw_only=True, frozen=True, slots=True)
class _ContainerMeta(_FormatMeta):
    writable: bool
    create_flags: frozendict[str, CreateFlag] = frozendict()

    @property
    def info(self: Self) -> InfoDict:
        # The annotations are required for the nested dictionaries to be checked as InfoDict values.
        flags: InfoDict = {}

        for name, flag in self.create_flags.items():
            entry: InfoDict = {'type': flag.type.__name__, 'default': flag.default, 'description': flag.doc}

            if flag.choices:
                entry['choices'] = flag.choices

            flags[name] = entry

        return super().info | {
            'writable': self.writable,
            'create_flags': flags,
        }


class Container(
    Node, FormatBase, ABC,
    meta=_ContainerMeta,
    base=True,
):
    '''Base class for container types.

       Actual implementations should inherit from the Archive or
       CompressedFile base classes instead.'''
    __slots__ = ()
    META: ClassVar[_ContainerMeta]

    def __init__(self: Self, path: Path | str, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
        if not issubclass(self.__class__, (Archive, CompressedFile)):
            raise RuntimeError('Container cannot be subclassed directly')

        super().__init__(path, skip_container_formats=skip_container_formats)

    @classmethod
    def __init_subclass__(
        cls: type[Container],
        /, *,
        meta: type[_ContainerMeta] = _ContainerMeta,
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        priority: int = -1,
        create_flags: frozendict[str, CreateFlag] = frozendict(),
        **kwargs: Any,
    ) -> None:
        writable = issubclass(cls, WritableContainer)

        if create_flags and not writable:
            raise TypeError('Only writable container formats can declare creation flags')

        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            priority=priority,
            writable=writable,
            create_flags=create_flags,
            **kwargs,
        )

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'format': self.META.id,
        }

    @abstractmethod
    def extract_all(self: Self, target: Path | Node) -> None:
        '''Extract all parts of the container to the specified path.

           For compressed files, this should be equivalent to
           CompressedFile.extract().

           For containers that contain multiple files, this should
           extract each individual member within the container.'''

    def convert(self: Self, container: type[WritableContainer], target: Path, flags: Mapping[str, CreateFlagValue] = frozendict()) -> None:
        '''Convert the container into another container format.

           The `flags` are passed on to the create() method of the target format.'''
        container.create(self, target, flags)

    @classmethod
    @abstractmethod
    def _structure_match(cls: type[Container], path: Path) -> bool:
        '''Indicate whether the structure of the specified file is valid for this container format.'''

    @classmethod
    def check_structure(cls: type[Container], path: Path) -> bool:
        '''Indicate whether the specified path is a file with a valid structure for this container format.

           Unlike format detection, this ignores the name of the file.'''
        return path.is_file() and cls._structure_match(path)

    @classmethod
    def _match_format(
        cls: type[Container],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        if not isinstance(file, Path):
            file = file.path

        if not file.is_file():
            return FormatMatch.NO_MATCH

        if ignore_extensions:
            return FormatMatch.STRUCTURE_MATCH if cls._structure_match(file) else FormatMatch.NO_MATCH

        if file.name.lower().endswith(tuple(cls.META.file_extensions)):
            if cls._structure_match(file):
                return FormatMatch.FULL_MATCH

            return FormatMatch.EXTENSION_MATCH

        return FormatMatch.NO_MATCH


type CreateProgress = Callable[[int], None]

_CREATE_PROGRESS: Final[ContextVar[CreateProgress | None]] = ContextVar('frit_create_progress', default=None)


@contextlib.contextmanager
def observe_creation(progress: CreateProgress) -> Generator[None, None, None]:
    '''Observe container creation progress within the current context.

       While the context is active, `progress` is called by
       `WritableArchive.create()` and `WritableCompressedFile.create()`
       with increments in the number of uncompressed bytes read from the
       source. Data a format reads more than once is counted each time it
       is read. When members are compressed concurrently, their reads may
       be reported together at completion. `progress` is called on the
       thread doing the creation.'''
    token = _CREATE_PROGRESS.set(progress)
    try:
        yield
    finally:
        _CREATE_PROGRESS.reset(token)


class _ObservedSource:
    '''A source stream that reports the bytes read from it to a creation progress observer.

       Instances are not safe for concurrent use from several threads.'''
    __slots__ = ('__progress', '__source')

    def __init__(self: Self, source: ROBinary, progress: CreateProgress, /) -> None:
        self.__source = source
        self.__progress = progress

    def read(self: Self, size: int = -1) -> bytes:
        data = self.__source.read(size)
        if data:
            self.__progress(len(data))
        return data

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return self.__source.seek(offset, whence)

    def tell(self: Self) -> int:
        return self.__source.tell()


def _observed(source: ROBinary) -> ROBinary:
    '''Wrap a source stream to report the bytes read from it, if creation progress is being observed.'''
    progress = _CREATE_PROGRESS.get()
    return source if progress is None else _ObservedSource(source, progress)


class WritableContainer(ABC):
    '''Base class for all writable container types.'''
    __slots__ = ()

    @classmethod
    def check_flags(cls: type[WritableContainer], flags: Mapping[str, CreateFlagValue]) -> frozendict[str, CreateFlagValue]:
        '''Validate creation flags against those declared by the format.

           Returns the flags with defaults filled in for those not given.
           Raises ValueError for flags the format does not declare, values
           that are not exactly of the declared type, and string values
           that are not among the declared choices.'''
        meta = cast('type[Container]', cls).META
        declared = meta.create_flags
        ret = {name: flag.default for name, flag in declared.items()}

        for name, value in flags.items():
            if name not in declared:
                raise ValueError(f'Unknown flag {name!r} for {meta.id} containers')

            flag = declared[name]

            if type(value) is not flag.type:
                raise ValueError(f'Flag {name!r} for {meta.id} containers must be of type {flag.type.__name__}')

            if flag.choices and value not in flag.choices:
                raise ValueError(f'Flag {name!r} for {meta.id} containers must be one of: {", ".join(flag.choices)}')

            ret[name] = value

        return frozendict(ret)

    @classmethod
    @abstractmethod
    def create(
        cls: type[WritableContainer],
        source: Container | Path | Node,
        target: Path,
        flags: Mapping[str, CreateFlagValue] = frozendict(),
    ) -> Container:
        '''Create a new Container from a specified source.

           The `flags` select format-specific options for creating the
           container, as declared by the `create_flags` of the format.
           They are validated with check_flags() before the target is
           created.'''


class CompressedFile(
    FileBase, Container,
    base=True,
):
    '''Base class for compressed files.'''
    __slots__ = ()

    @property
    def file_name(self: Self) -> str:
        '''The name of the node with the outermost matching file extension removed.

           Matching is case-insensitive. If more than one of the format's file
           extensions matches, the shortest is removed, so only the outermost
           layer of a compound extension is stripped. If none match, the name
           is returned unchanged.'''
        name = self.name
        lowered = name.lower()
        matches = [ext for ext in self.META.file_extensions if lowered.endswith(ext.lower())]

        return name[:-len(min(matches, key=len))] if matches else name

    def open_sequential(self: Self) -> ROBinaryFile:
        '''Open the uncompressed data for reading once from start to end.

           open('r') may wrap the decompressed data so that it can be read
           in any order without decompressing it more than once, which
           costs a temporary copy of the data. This returns the data
           without that wrapping, for callers that read it sequentially,
           so seeking in the result may be slow. The default
           implementation returns open('r').'''
        return self.open('r')

    def copy_to(self: Self, target: WRBinary) -> None:
        with self.open_sequential() as source:
            copy_file_data(source, target)

    def recorded_hashes(self: Self) -> Mapping[str, ContainerHash]:
        '''Return recorded and verified hashes for the compressed data, if available.'''
        return {}

    def _verification_hashes(self: Self) -> Mapping[str, ContainerHash]:
        '''Return the results of a full integrity scan, or an empty mapping to request a decoder scan.'''
        return self.recorded_hashes()

    def extract(self: Self, target: Path | Node | WRBinary) -> None:
        '''Extract the uncompressed bytes to a file, directory, or binary stream.

           Extracting to a path that already exists, including a dangling
           symbolic link, raises FileExistsError. Links at the destination
           are never followed.'''
        if isinstance(target, Node):
            target = target.path

        if isinstance(target, Path):
            if target.is_dir():
                target = target / self.path.stem
            elif os.path.lexists(target):
                raise _exists_error(target)

            target.parent.mkdir(parents=True, exist_ok=True)

            with target.open('xb') as output:
                self.copy_to(output)
        else:
            self.copy_to(target)

    def extract_all(self: Self, path: Path | Node) -> None:
        self.extract(path)

    @overload
    def open_raw(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open_raw(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    def open_raw(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        '''Open the raw compressed file instead of the file it contains.'''
        return open_shared(self.path) if mode == 'r' else self.path.open('wb')


class WritableCompressedFile(
    CompressedFile, WritableContainer, ABC,
    base=True,
):
    '''Base class for writable compressed-file types.'''
    __slots__ = ()

    @classmethod
    def create(
        cls: type[WritableCompressedFile],
        source: Container | Path | Node,
        target: Path,
        flags: Mapping[str, CreateFlagValue] = frozendict(),
    ) -> CompressedFile:
        '''Create a new compressed file from the source.

           If the source is a CompressedFile, then the contents of that
           CompressedFile will be used to create the new CompressedFile.

           If the source is an Archive with a single file, a
           CompressedFile will be created from the contents of that
           archive.

           If the source is a File or a Path, then that file will be
           compressed.

           Otherwise, ValueError is raised.

           The target MUST NOT exist. If it does, including as a dangling
           symbolic link, FileExistsError is raised and the target is left
           unchanged.

           Creation flags are validated with check_flags() before the
           target is created. Progress can be followed with
           observe_creation().'''
        cls.check_flags(flags)

        match source:
            case Archive():
                members = source.file_members
                if len(members) != 1:
                    raise ValueError('A source archive must contain exactly one member.')

                name = members[0]

                with source.open_member(name) as src:
                    ret = cls._create_from_stream(_observed(src), target, name)
            case CompressedFile():
                with source.open('r') as src:
                    ret = cls._create_from_stream(_observed(src), target, source.path.stem)
            case File():
                with source.open('r') as src:
                    ret = cls._create_from_stream(_observed(src), target, source.path.name)
            case Path():
                with open_shared(source) as src:
                    ret = cls._create_from_stream(_observed(src), target, source.name)
            case _:
                raise ValueError('Unsupported source for creating a compressed file.')

        return ret

    @classmethod
    @abstractmethod
    def _create_from_stream(cls: type[WritableCompressedFile], source: ROBinary, target: Path, name: str = '') -> CompressedFile:
        '''Create a compressed file from a readable binary data stream.'''


class _ArchiveHandle:
    '''An open backend handle for an Archive, managed by the shared handle pool.

       The handle is closed once it has left the pool and no operation
       is using it: immediately when the last lease is released or the
       handle is evicted, whichever happens last, or otherwise when the
       handle is garbage collected.

       The usage lock serializes use of handles whose backend is not
       safe for concurrent use. It is independent of leasing and
       eviction, which never wait for it.

       __weakref__ is included in __slots__ because weakref.finalize()
       requires weak references to the handle.'''
    __slots__ = (
        '__cached',
        '__finalizer',
        '__leases',
        '__lock',
        '__weakref__',
        'handle',
        'key',
        'usage',
    )

    def __init__(self: Self, handle: object, close: Callable[[object], None], /) -> None:
        self.handle = handle
        self.key = next(_ARCHIVE_HANDLE_KEYS)
        self.usage = RLock()
        self.__cached = True
        self.__leases = 0
        self.__lock = Lock()
        self.__finalizer = weakref.finalize(self, close, handle)

    @property
    def closed(self: Self) -> bool:
        '''True if the backend handle has been closed.'''
        return not self.__finalizer.alive

    def acquire(self: Self) -> bool:
        '''Lease the handle, returning False if it is no longer pooled or has been closed.'''
        with self.__lock:
            if not self.__cached or self.closed:
                return False

            self.__leases += 1
            return True

    def release(self: Self) -> None:
        '''End a lease, closing the handle if it was the last one and the handle is no longer pooled.'''
        with self.__lock:
            self.__leases -= 1
            close = not self.__leases and not self.__cached

        if close:
            self.__finalizer()

    def evict(self: Self) -> None:
        '''Mark the handle as no longer pooled, closing it if it is not leased.'''
        with self.__lock:
            self.__cached = False
            close = not self.__leases

        if close:
            self.__finalizer()


ARCHIVE_HANDLE_LIMIT: Final = 64
'''The maximum number of idle archive backend handles kept open at once.'''
_ARCHIVE_HANDLE_KEYS: Final = itertools.count()
_ARCHIVE_HANDLES: Final[Cache[int, _ArchiveHandle]] = Cache(
    maxsize=ARCHIVE_HANDLE_LIMIT,
    on_evict=lambda _, handle: handle.evict(),
)


class Archive(
    DirectoryBase, Container, ABC,
    base=True
):
    '''Base class for archive files.

       Backends that need an open handle to the archive file MUST obtain
       it through _handle() instead of keeping one open for the lifetime
       of the node, so that the number of open archive files stays
       bounded no matter how many Archive nodes exist. Handles are
       kept in a shared pool of at most ARCHIVE_HANDLE_LIMIT handles
       and reopened on demand after being evicted.

       Backends whose handles are not safe for concurrent use from
       multiple threads MUST leave _HANDLE_THREAD_SAFE as False, in
       which case _handle() lets only one thread use a handle at a time.'''
    __slots__ = (
        '__handle',
        '__handle_lock',
    )
    _HANDLE_THREAD_SAFE: ClassVar[bool] = False

    def __init__(self: Self, path: Path | str, *args: Any, skip_container_formats: Collection[str] = frozenset()) -> None:
        self.__handle: _ArchiveHandle | None = None
        self.__handle_lock = Lock()
        super().__init__(path, *args, skip_container_formats=skip_container_formats)

    def _open_handle(self: Self) -> object:
        '''Open a new backend handle for the archive.

           Backends that use _handle() MUST override this.'''
        raise NotImplementedError

    @staticmethod
    def _close_handle(handle: object) -> None:
        '''Close a backend handle returned by _open_handle().

           Backends that use _handle() MUST override this.'''
        raise NotImplementedError

    @contextlib.contextmanager
    def _handle(self: Self) -> Generator[object, None, None]:
        '''Lease an open backend handle for the duration of the block.

           The handle stays open while leased, even if it is evicted from
           the pool in the meantime. Objects obtained from the handle that
           outlive the block MUST remain usable after the handle is closed.

           Unless _HANDLE_THREAD_SAFE is True, other threads wait until
           the block exits before using the same handle. The same thread
           can nest _handle() blocks.'''
        with self.__handle_lock:
            handle = self.__handle

            if handle is not None and handle.acquire():
                _ARCHIVE_HANDLES.get(handle.key)
            else:
                handle = _ArchiveHandle(self._open_handle(), self._close_handle)
                handle.acquire()
                self.__handle = handle
                _ARCHIVE_HANDLES[handle.key] = handle

        try:
            if self._HANDLE_THREAD_SAFE:
                yield handle.handle
            else:
                with handle.usage:
                    yield handle.handle
        finally:
            handle.release()

    @property
    @abstractmethod
    def members(self: Self) -> Sequence[str]:
        '''A sequence of members within the archive as strings.

           Directory entries MUST end with a slash.'''

    @property
    def file_members(self: Self) -> tuple[str, ...]:
        '''The archive member names excluding directory entries.'''
        return tuple(member for member in self.members if not member.endswith(('/', os.path.sep)))

    def member_name(self: Self, path: Path) -> str:
        '''Return the name of the member that a path within the archive refers to.

           Slashes at the start of a name, repeated slashes, and `.` and
           `..` components are not part of the path of the member, as
           described for join_archive_member(). A member without them is
           preferred if there are several for the same path, and then the
           one that is listed first. If no file has the path, the name that a member
           with this path would normally have is returned, which is an
           empty string for the path of the archive itself.

           Raises ValueError if the path is not within the archive.'''
        # The components are joined here, as a Path that starts with something that looks like a drive letter gets a
        # leading `.` component when it is converted to a string on Windows.
        parts = path.relative_to(self.path).parts

        if not parts:
            return ''

        portable = '/'.join(parts)
        members = self.members

        for name in (os.path.sep.join(parts), portable):
            if name in members:
                return name

        slashes = ('/', os.path.sep)
        others = (member for member in members if _IRREGULAR_MEMBER.search(member) is not None and not member.endswith(slashes))
        return next((member for member in others if _relative_member(member).parts == parts), portable)

    @abstractmethod
    def open_member(self: Self, member: str) -> ROBinaryFile:
        '''Open an archive member as a read-only file.'''

    def read_member_prefixes(self: Self, members: Sequence[str], size: int, /) -> Mapping[str, bytes] | None:
        '''Read prefixes of selected files in one batch if the backend supports it.

           Members are unique file names in archive order. Return None
           when bulk reading is unavailable so callers can open members
           individually. Backends still check each selected member for
           read and integrity errors as when opening it.'''
        return None

    def _verification_entries(
        self: Self,
    ) -> Iterator[tuple[str, Callable[[], Mapping[str, ContainerHash]], Callable[[], ROBinaryFile]]]:
        '''Yield the file entries and their verification operations.'''
        seen: set[str] = set()
        for name in self.file_members:
            if name in seen:
                raise ValueError(f'Archive backend cannot address duplicate member {name!r}')
            seen.add(name)
            yield name, partial(self.member_hashes, name), partial(self.open_member, name)

    def _verification_hashes(self: Self) -> Mapping[str, ContainerHash]:
        '''Return checks for archive-wide digests exposed by the backend.'''
        return {}

    def member_hashes(self: Self, member: str) -> Mapping[str, ContainerHash]:
        '''Return recorded and verified hashes for an archive member, if the backend exposes them.'''
        return {}

    def member_digests(self: Self, member: str) -> Mapping[str, RecordedDigest]:
        '''Return the digests the archive records for a member, without reading or verifying the member data.

           The keys MUST be the same as those of member_hashes(), and
           every digest member_hashes() reports MUST be included, so that
           callers can use these in place of member_hashes(). The default
           implementation returns an empty mapping.'''
        return {}

    def member_recorded_size(self: Self, member: str) -> int | None:
        '''Return the uncompressed size the archive records for a file member, without reading its data.

           This is used by ArchiveMemberFile.recorded_size(), and follows
           the rules described for FileBase.recorded_size(). The default
           implementation returns None.'''
        return None

    def extract_member(self: Self, member: str, target: WRBinary) -> None:
        '''Extract the specified member from the archive into the target file object.'''
        with self.open_member(member) as src:
            copy_file_data(src, target)

    def extract_all(self: Self, target: Path | Node) -> None:
        '''Extract members without overwriting files or following existing destination links.

           If extraction fails, directories and complete members already extracted may remain.'''
        if isinstance(target, Node):
            target = target.path

        self._extract_members(target, ((member, *archive_member_path(member)) for member in self.members))

    def extract_directory(self: Self, directory: Path, target: Path) -> None:
        '''Extract the contents of the specified archive directory into target.

           The directory is relative to the root of the archive. Its
           descendants retain their paths relative to that directory. If extraction fails,
           directories and complete members already extracted may remain.'''
        prefix = directory.parts
        members = []
        found = False
        file_at_root = False
        for member in self.members:
            parts, is_directory = archive_member_path(member)
            if parts[:len(prefix)] != prefix:
                continue
            relative = parts[len(prefix):]
            if relative:
                members.append((member, relative, is_directory))
            elif not is_directory:
                file_at_root = True
            found |= bool(relative) or is_directory
        if found and file_at_root:
            raise ValueError(f'Conflicting archive paths: {directory}')
        if not found:
            raise ValueError(f'Directory {directory} does not exist in {self.path}')

        self._extract_members(target, members)

    def _extract_members(self: Self, target: Path, members: Iterable[tuple[str, tuple[str, ...], bool]]) -> None:
        '''Extract members with their destination components and directory flags.'''
        if target.is_symlink() or target.is_junction():
            raise ValueError('Extraction directory must not be a link')
        plan = tuple(members)
        destinations: dict[Path, bool] = {}
        for _, parts, directory in plan:
            path = target
            for index, part in enumerate(parts, start=1):
                path = path / part
                needs_directory = directory or index < len(parts)
                if path in destinations:
                    if not needs_directory or not destinations[path]:
                        raise FileExistsError(errno.EEXIST, 'Conflicting archive paths', path)
                    continue
                if path.is_symlink() or path.is_junction():
                    raise ValueError('Extraction path must not contain links')
                if path.exists() and (not needs_directory or not path.is_dir()):
                    raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), path)
                destinations[path] = needs_directory

        target.mkdir(parents=True, exist_ok=True)

        # Directory-relative descriptors keep traversal confined even if a
        # directory is renamed or replaced while extraction is in progress.
        if os.open in os.supports_dir_fd and hasattr(os, 'O_NOFOLLOW'):
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            root = os.open(target, flags)
            try:
                for member, parts, directory in plan:
                    self._extract_confined_member(root, member, parts, directory, flags)
            finally:
                os.close(root)
            return

        # On hosts without directory-relative opens, reject existing links
        # in every component and create files exclusively.
        for member, parts, directory in plan:
            parent = target
            for part in parts if directory else parts[:-1]:
                parent = parent / part
                if parent.is_symlink() or parent.is_junction():
                    raise ValueError('Extraction path must not contain links')
                parent.mkdir(exist_ok=True)
            if not directory:
                with new_output(parent / parts[-1]) as output:
                    self.extract_member(member, output)

    def _extract_confined_member(
        self: Self, root: int, member: str, parts: tuple[str, ...], directory: bool, flags: int,
    ) -> None:
        '''Extract a member relative to an open directory without following links.'''
        with contextlib.ExitStack() as stack:
            parent = root
            for part in parts if directory else parts[:-1]:
                try:
                    os.mkdir(part, dir_fd=parent)
                except FileExistsError:
                    pass
                parent = os.open(part, flags, dir_fd=parent)
                stack.callback(os.close, parent)
            if not directory:
                with new_output(Path(parts[-1]), dir_fd=parent) as output:
                    self.extract_member(member, output)

    @property
    def children(self: Self) -> Sequence[Node]:
        return self._member_children(self.path)

    def _member_children(self: Self, directory: Path) -> Sequence[Node]:
        '''Enumerate direct children, including directories implied by member paths.'''
        relative = directory.relative_to(self.path)
        paths: dict[Path, None] = dict()

        for member in self.members:
            path = _relative_member(member)
            if not path.is_relative_to(relative):
                continue
            parts = path.relative_to(relative).parts
            if parts:
                paths[join_archive_member(directory, parts[0])] = None

        return tuple(get_node(x, skip_container_formats=self.skip_container_formats) for x in paths)


type MemberOpener = Callable[[], AbstractContextManager[ROBinary]]
'''A function that opens the data of a new archive member, as for WritableArchive.create_from_members().'''


class _ArchiveWriter(Protocol):
    '''The operation shared by all archive creation backends.'''
    __slots__ = ()

    def close(self: Self) -> None: ...


class WritableArchive[AT: _ArchiveWriter](
    Archive, WritableContainer, ABC,
    base=True,
):
    '''Base class for writable archive types.'''
    __slots__ = ()

    @classmethod
    def create(
        cls: type[WritableArchive[AT]],
        source: Container | Path | Node,
        target: Path,
        flags: Mapping[str, CreateFlagValue] = frozendict(),
    ) -> Archive:
        '''Create a new archive from the source.

           If the source is a Container object, then an archive containing
           the contents of that Container object will be created.

           If the source is a Path or a non-Container Node object,
           then an archive will be created containing the contents of
           the filesystem path it references.

           If creating the archive fails after the target file has been
           created, the partially written target is removed before the
           original exception is re-raised.

           The creation flags are validated with check_flags() before the
           target is created, and passed to _new_archive() with defaults
           filled in.

           Progress can be followed with observe_creation().

           Internally this uses create_from_members(), and through it the
           _new_archive() and _write_members() methods.'''
        return cls.create_from_members(cls._source_members(source, target.resolve()), target, flags)

    @classmethod
    def create_from_members(
        cls: type[WritableArchive[AT]],
        members: Iterable[tuple[str, MemberOpener]],
        target: Path,
        flags: Mapping[str, CreateFlagValue] = frozendict(),
    ) -> Archive:
        '''Create a new archive from pairs of a member name and a function that opens its data.

           The names separate folders with `/`, and MUST be different from
           each other. Each function MUST return a context manager for a
           stream positioned at the start of the data, and is called once.
           The members are added in the given order, unless the format
           defines an order itself. Some formats read several members at
           once in different threads, so the functions and streams of
           different members MUST NOT depend on each other.

           The flags, progress, and failures are handled as for create().'''
        archive = cls._new_archive(target, cls.check_flags(flags))
        completed = False

        try:
            cls._write_members(archive, members, _CREATE_PROGRESS.get())
            archive.close()
            completed = True
        finally:
            if not completed:
                # _new_archive() creates the target exclusively, so it is ours to remove.
                try:
                    archive.close()
                except Exception:
                    _LOGGER.debug(f'Ignoring error while closing failed archive {target}', exc_info=True)

                # Removing the archive fails on Windows if it could not be closed, which MUST NOT hide the original error.
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    _LOGGER.warning(f'Could not remove failed archive {target}', exc_info=True)

        return get_node(target, cls)

    @classmethod
    def is_valid_output(cls: type[WritableArchive[AT]], path: Path, flags: Mapping[str, CreateFlagValue] = frozendict()) -> bool:
        '''Return whether an existing archive is a valid example of what create() writes with the given flags.

           This is used to decide whether an archive can be copied instead
           of being created again, and says nothing about its members. The
           default only checks that the file is in this format, as for
           check_structure(). Formats whose flags select a variant that can
           be recognized SHOULD override this to check for it. `flags` are
           validated with check_flags().'''
        cls.check_flags(flags)
        return cls.check_structure(path)

    @staticmethod
    def _source_members(source: Container | Path | Node, target: Path) -> Iterable[tuple[str, Callable[[], ROBinaryFile]]]:
        '''Enumerate member names and openers, excluding the output archive.'''
        def open_file(path: Path) -> ROBinaryFile:
            return open_shared(path)

        match source:
            case Archive():
                for item in source.members:
                    yield item, partial(source.open_member, item)
                return
            case CompressedFile():
                yield source.path.stem, partial(source.open, 'r')
                return
            case File():
                yield source.path.name, partial(source.open, 'r')
                return
            case Directory():
                directory = source.path
            case Path():
                if source.is_file():
                    yield source.name, partial(open_file, source)
                    return
                if not source.is_dir():
                    raise ValueError('Specified path is not a regular file or directory.')
                directory = source
            case _:
                raise ValueError('Unsupported source for creating an archive.')

        for path in directory.rglob('*'):
            if path.is_file() and path.resolve() != target:
                yield str(path.relative_to(directory)), partial(open_file, path)

    @classmethod
    def _write_members(
        cls: type[WritableArchive[AT]],
        archive: AT,
        members: Iterable[tuple[str, MemberOpener]],
        progress: CreateProgress | None,
    ) -> None:
        '''Write members, using _new_member() for each in the default implementation.'''
        for name, opener in members:
            with opener() as source:
                cls._new_member(archive, name, source if progress is None else _ObservedSource(source, progress))

    @classmethod
    @abstractmethod
    def _new_archive(cls: type[WritableArchive], path: Path, flags: frozendict[str, CreateFlagValue]) -> AT:
        '''Create a new archive file at the given path of the associated type.

           The create_from_members() method, which create() uses, will
           call this once each time it is invoked to get a reference to
           the archive being created, passing in the path to the archive
           file to create and the validated creation flags, including
           defaults for those that were not given.

           The file at the specified path MUST be created exclusively.
           If a file already exists at the specified path, this MUST
           raise an exception without modifying that file, as create()
           removes the target if adding members to the archive fails.

           This should return a reference to the archive to pass to
           _write_members() and close() once all files have been added.'''

    @classmethod
    @abstractmethod
    def _new_member(cls: type[WritableArchive], archive: AT, name: str, source: ROBinary) -> None:
        '''Add the contents of a source stream to the archive with the given member name.

           The default _write_members() method calls this once per file,
           passing the archive reference from _new_archive(), the member name,
           and a read-only file-like object which contains the file data
           for the new member.'''


class ArchiveMemberBase(Node, ABC):
    '''Base class for archive members.'''
    __slots__ = (
        '__archive',
    )

    def __init__(
        self: Self,
        path: Path,
        /, *,
        skip_container_formats: Collection[str] = frozenset(),
    ) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        archive = self._get_archive(path, skip_container_formats)

        if archive is None:
            raise ValueError('Path is not within a parent archive.')

        self.__archive = archive

    @staticmethod
    def _member_path(path: Path, archive: Archive) -> str:
        '''The path to a specific member within the archive.'''
        return archive.member_name(path)

    @classmethod
    def _get_archive(cls: type[ArchiveMemberBase], path: Path, skip_container_formats: Collection[str] = frozenset()) -> Archive | None:
        '''Get the archive the specified path is part of.

           Files in container formats with their ID or an alias listed in
           `skip_container_formats` are not treated as archives, so a
           path within one is not part of any archive.'''
        if path.exists():
            return None

        # Archives are always regular files, so a missing path whose nearest existing ancestor is a directory cannot be
        # within one. Walking its ancestors would record each of them as a dependency, so that unrelated changes to any
        # of them, such as files created next to them, would invalidate cached data about the path.
        fingerprint = path_fingerprint(path)

        if fingerprint is None or stat.S_ISDIR(fingerprint[3]):
            return None

        parent = get_node(path.parent, skip_container_formats=skip_container_formats)
        last_parent = None

        while parent is not last_parent:
            if isinstance(parent, Archive):
                break

            last_parent = parent
            parent = last_parent.parent

        if not isinstance(parent, Archive):
            return None

        try:
            cls._member_path(path, parent)
        except ValueError:
            return None

        return parent

    @property
    def archive(self: Self) -> Archive:
        '''The archive the node is a member of.'''
        return self.__archive

    @property
    def member_path(self: Self) -> str:
        '''The path of the node within the archive.'''
        return self._member_path(self.path, self.__archive)


class ArchiveMemberDirectory(ArchiveMemberBase, DirectoryBase):
    '''Node class for directories within archive files.'''
    __slots__ = ()

    @property
    def children(self: Self) -> Sequence[Node]:
        return self.archive._member_children(self.path)


class ArchiveMemberFile(ArchiveMemberBase, FileBase):
    '''Node class for files within archive files.'''
    __slots__ = ()

    def recorded_size(self: Self) -> int | None:
        return self.archive.member_recorded_size(self.member_path)

    @overload
    def open(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    def open(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        if mode == 'w':
            raise ValueError('Individual archive members may only be opened for reading.')

        return self.archive.open_member(self.member_path)


N = TypeVar('N', bound=Node)


@overload
def get_node(path: Path, node_type: None = None, *, skip_container_formats: Collection[str] = frozenset()) -> Node: ...


@overload
def get_node(path: Path, node_type: type[N], *, skip_container_formats: Collection[str] = frozenset()) -> N: ...


def get_node(path: Path, node_type: type[N] | None = None, *, skip_container_formats: Collection[str] = frozenset()) -> N | Node:
    '''Get the Node object representing the given path.

       Container formats with their ID or an alias listed in
       `skip_container_formats` are never used: a file in such a format
       is represented as a plain File, and a path within one does not
       exist, just like a path within any other regular file. The
       returned Node records these exclusions, and applies them to the
       nodes it looks up in turn. When several container formats tie
       for the best match at the same priority, the format with the
       lexically first canonical ID supplies the node. This keeps
       detection of files inside the container independent of plugin
       load order.

       Nodes are cached separately for each set of excluded formats, and
       a cached Node is reused only while the on-disk state it was
       created from appears unchanged, as described for
       frit.core.util.path_fingerprint(). The path is recorded with that
       fingerprint for frit.core.util.track_path_dependencies(), along with
       any dependencies observed while identifying or opening the node. A
       Node created in spite of an error, as described for
       frit.core.util.track_read_errors(), is not cached.'''
    skip = frozenset(skip_container_formats)
    key = (path, skip, get_max_expanded_size())

    with _node_lock(path):
        fingerprint = path_fingerprint(path)
        record_path_dependency(path, fingerprint)
        cached = _NODE_CACHE.get(key)
        if cached is not None:
            node, original, prior_dependencies = cached
            if original == fingerprint and path_dependencies_unchanged(prior_dependencies):
                if node_type is not None and not isinstance(node, node_type):
                    raise ValueError(f'Invalid node type for path {path}')
                for dependency, observed in prior_dependencies:
                    record_path_dependency(dependency, observed)
                return node

        ret: Node | None = None
        with track_path_dependencies() as dependencies, track_read_errors() as errors:
            if node_type is not None:
                ret = node_type(path, skip_container_formats=skip)
            elif path.is_dir():
                ret = Directory(path, skip_container_formats=skip)
            elif path.is_file():
                fmts = CONTAINER_REGISTRY.detect_format(path, skip_formats=skip)

                if fmts:
                    fmt, match = min(fmts, key=lambda result: result[0].META.id)

                    if match >= FormatMatch.PARTIAL_STRUCTURE_MATCH:
                        ret = fmt(path, skip_container_formats=skip)

                if ret is None:
                    ret = File(path, skip_container_formats=skip)
            elif not path.exists():
                archive = ArchiveMemberBase._get_archive(path, skip)

                if archive is not None:
                    members = archive.members
                    member_path = ArchiveMemberBase._member_path(path, archive)
                    relative = path.relative_to(archive.path)

                    if member_path in members:
                        ret = ArchiveMemberFile(path, skip_container_formats=skip)
                    elif any(_relative_member(x).is_relative_to(relative) for x in members):
                        ret = ArchiveMemberDirectory(path, skip_container_formats=skip)
                    else:
                        raise ValueError('Path does not exist within archive.')

            if ret is None:
                ret = Node(path, skip_container_formats=skip)

        if not errors.found:
            _NODE_CACHE[key] = (ret, fingerprint, frozenset(item for item in dependencies if item[0] != path))
        return ret


__WINDOWS_CLEANUP_TABLE: Final = frozendict(str.maketrans(
    ':<>|"?*',
    '_______',
))


def _relative_member(member: str) -> Path:
    '''Return the name of an archive member as a path relative to the archive, which never leads out of it.'''
    # The leading `.` component is dropped, but keeps names from being parsed as absolute paths, or as starting with a
    # drive letter on Windows.
    path = Path(f'./{member}')
    return Path('/'.join(('.', *(part for part in path.parts if part != os.path.pardir)))) if os.path.pardir in path.parts else path


def has_member_path(member: str) -> bool:
    '''Return whether a path refers to an archive member with this name, which is not the case for names such as `..`.

       join_archive_member() returns the path of the archive itself for
       the names of other members, so they cannot be opened by path.'''
    # The last component of a name with any other ending is always a part of the path.
    return member[-1:] not in ('', '.', '/', os.path.sep) or bool(_relative_member(member).parts)


def join_archive_member(directory: Path, member: str) -> Path:
    '''Return the path of an archive member with a name relative to `directory`, which is an archive or a directory within one.

       This MUST be used instead of the `/` operator of Path, which drops
       `directory` if the name of the member starts with a slash, or, on
       Windows, looks like it starts with a drive letter, such as
       `x:y.bin`. Slashes at the start of the name, repeated slashes,
       and `.` and `..` components are left out, as they are when members
       are extracted, so that the path never leads out of `directory`. Archive.member_name() returns
       the name of the member for it. The path is `directory` itself if
       nothing is left of the name, as described for has_member_path().'''
    return directory.joinpath('/'.join(('.', *_relative_member(member).parts)))


def join_sibling(directory: Path, name: str, skip_container_formats: Collection[str] = frozenset()) -> Path:
    '''Return the path of a file that another file in `directory` refers to by a path relative to it.

       This is the same as using the `/` operator of Path, unless
       `directory` is within an archive. The path returned is then always
       that of a member of the archive: `..` components are resolved
       lexically, and have no effect at the root of the archive, and names
       that look like they start with a drive letter, but are not absolute
       paths, are kept as they are. Raises InvalidPath for an absolute
       path within an archive, which includes any path that starts with a
       slash. Containers are identified as described for get_node().'''
    path = Path(name)

    # Directories on disk are not looked up, as that would record them as dependencies, so that unrelated changes to
    # them would invalidate cached data about the file.
    if (not path.anchor and os.path.pardir not in path.parts) or directory.is_dir():
        return directory / path

    match get_node(directory, skip_container_formats=skip_container_formats):
        case Archive(path=root) | ArchiveMemberDirectory(archive=Archive(path=root)):
            pass
        case _:
            return directory / path

    if path.root:
        raise InvalidPath(f'A file in an archive refers to another file by an absolute path: {name!r}')

    parts = list(directory.relative_to(root).parts)

    for part in Path(f'./{name}').parts:
        if part == os.path.pardir:
            del parts[-1:]
        else:
            parts.append(part)

    return root.joinpath('/'.join(('.', *parts)))


def clean_member_path(member: str) -> str:
    '''Clean up an archive member path.

       - Convert to host path separator
       - Remove drive letters if present
       - Remove UNC host/share if present
       - Remove redundant path separators
       - Remove any '.' and '..' entries
       - Convert illegal characters to '_'

       This is generally consistent with how the zipfile module in the
       standard library handles path cleanup.'''
    ret = member.replace('/', os.path.sep)

    if os.path.altsep:
        ret = ret.replace(os.path.altsep, os.path.sep)

    ret = os.path.splitdrive(ret)[1]
    ret = os.path.sep.join(x for x in ret.split(os.path.sep) if x not in ('', os.path.curdir, os.path.pardir))

    if os.path.sep == '\\':
        ret = ret.translate(__WINDOWS_CLEANUP_TABLE)
        parts = (x.rstrip(' .') for x in ret.split(os.path.sep))
        ret = os.path.sep.join(x for x in parts if x)

    return ret


def archive_member_path(member: str) -> tuple[tuple[str, ...], bool]:
    '''Return a member's normalized destination components and whether it denotes a directory.'''
    if '\0' in member:
        raise ValueError('Archive member name contains NUL')
    parts = Path(clean_member_path(member)).parts
    if not parts:
        raise ValueError('Archive member has an empty destination')
    return parts, member.endswith(('/', os.path.sep))
