# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for all patch types.'''

import logging
import os

from abc import ABC, abstractmethod
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast, overload
from weakref import WeakKeyDictionary
lazy from hashlib import sha256
lazy from pathlib import Path
lazy from threading import RLock

from ...types.file import ROBinary, ROFileBase, RWBinaryFile
from ...types.format import FormatBase, FormatMatch, _FormatMeta
from ...types.info import InfoDict, ObjectInfo
lazy from .exceptions import InvalidPatch, InvalidSource, UnreadablePatch
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...util import copy_file_data, file_size, read_exact, write_all

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from .. import FileObjectInfo

_LOGGER: Final = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True, kw_only=True)
class PatchLimits:
    '''Resource budgets; each limit MAY be disabled by setting it to None.

    Defaults permit 1 GiB of patch and decoded payload, 8 GiB of output,
    64 MiB of ROM normalization input, a million records, and 1 MiB per
    metadata field. Larger valid patches MUST opt into larger budgets.
    '''
    max_patch_size: int | None = 1 << 30
    max_decoded_size: int | None = 1 << 30
    max_output_size: int | None = 8 << 30
    max_normalization_size: int | None = 64 << 20
    max_records: int | None = 1_000_000
    max_metadata_size: int | None = 1 << 20

    def __post_init__(self: Self) -> None:
        values = (self.max_patch_size, self.max_decoded_size, self.max_output_size,
                  self.max_normalization_size, self.max_records, self.max_metadata_size)
        if any(value is not None and value < 0 for value in values):
            raise ValueError('Patch resource limits must be nonnegative or None')


DEFAULT_LIMITS: Final = PatchLimits()


def check_limit(size: int, maximum: int | None, label: str) -> None:
    if maximum is not None and size > maximum:
        raise InvalidPatch(f'{label} exceeds configured resource budget')


type GenerateProgress = Callable[[int], None]

_GENERATE_PROGRESS: Final[ContextVar[GenerateProgress | None]] = ContextVar('frit_generate_progress', default=None)


@contextmanager
def observe_generation(progress: GenerateProgress) -> Iterator[None]:
    '''Observe patch generation progress within the current context.

       While the context is active, `progress` is called by
       `CreatablePatch.generate()` implementations with positions in the
       target file. Each position is an offset such that the patch data
       generated so far accounts for every byte of the target before it.
       Positions are not guaranteed to increase monotonically, and the
       same position may be reported more than once, so observers that
       track the furthest position SHOULD keep the largest value seen.
       `progress` is called on the thread doing the generation.'''
    token = _GENERATE_PROGRESS.set(progress)
    try:
        yield
    finally:
        _GENERATE_PROGRESS.reset(token)


def generation_observer() -> GenerateProgress | None:
    '''Return the generation progress observer for the current context, or None.

       Generators SHOULD fetch the observer once, before their main loop,
       and call it with `report_generated()`'s semantics as they go.'''
    return _GENERATE_PROGRESS.get()


def report_generated(position: int) -> None:
    '''Report that the patch data generated so far accounts for the target before `position`.

       Does nothing when no observer is active. See `observe_generation()`.'''
    progress = _GENERATE_PROGRESS.get()
    if progress is not None:
        progress(position)


_STORAGE_LOCKS: Final[WeakKeyDictionary[object, RLock]] = WeakKeyDictionary()


def _storage_lock(file: object) -> RLock | None:
    try:
        return _STORAGE_LOCKS.get(file)
    except TypeError:
        return None


def read_at(file: ROBinary, offset: int, size: int) -> bytes:
    lock = _storage_lock(file)

    if lock is not None:
        with lock:
            file.seek(offset)
            return read_exact(file, size)

    file.seek(offset)
    return read_exact(file, size)


@dataclass(frozen=True, slots=True, kw_only=True)
class Payload:
    '''An immutable snapshot region, compared by size and content digest.

    Access through chunks() stays bounded. bytes() materializes the region
    only when the caller explicitly requests it. The owner MUST stay open.
    '''
    size: int
    digest: bytes
    offset: int = field(compare=False, repr=False)
    file: ROBinary = field(compare=False, repr=False)

    def chunks(self: Self) -> Iterator[bytes]:
        for start in range(0, self.size, 65536):
            yield read_at(self.file, self.offset + start, min(65536, self.size - start))

    def __bytes__(self: Self) -> bytes:
        return b''.join(self.chunks())


class Reader:
    '''An independently positioned, bounded parser over a patch snapshot.'''
    __slots__ = ('file', 'offset', 'end')

    def __init__(self: Self, file: ROBinary, offset: int, size: int) -> None:
        self.file = file
        self.offset = offset
        self.end = offset + size

    def skip(self: Self, size: int) -> int:
        if size < 0 or size > self.end - self.offset:
            raise InvalidPatch('Patch region exceeds remaining data')
        position = self.offset
        self.offset += size
        return position

    def read(self: Self, size: int) -> bytes:
        position = self.skip(size)
        try:
            return read_at(self.file, position, size)
        except IOError as error:
            raise InvalidPatch('Truncated patch data') from error

    def number(self: Self) -> int:
        return int.from_bytes(self.read(self.read(1)[0]), 'little')

    def payload(self: Self, size: int) -> Payload:
        start = self.skip(size)
        digest = sha256()
        for offset in range(0, size, 65536):
            digest.update(read_at(self.file, start + offset, min(65536, size - offset)))
        return Payload(size=size, digest=digest.digest(), offset=start, file=self.file)


@dataclass(kw_only=True, frozen=True, slots=True)
class GenerateFlag:
    '''Describes a flag accepted by a patch format's generate() and convert() methods.'''
    type: type[bool] | type[int]
    default: bool | int
    doc: str


@dataclass(kw_only=True, frozen=True, slots=True)
class _PatchMeta(_FormatMeta):
    read: bool = False
    create: bool = False
    generate_flags: frozendict[str, GenerateFlag] = frozendict()

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'supports_reading': self.read,
            'supports_creation': self.create,
            'generate_flags': {
                name: {'type': flag.type.__name__, 'default': flag.default, 'description': flag.doc}
                for name, flag in self.generate_flags.items()
            },
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class _Snapshot:
    '''Stored patch data of an existing patch, used by Patch.with_source() to construct a copy.'''
    stream: ROBinary
    size: int
    name: str | Path
    path: Path


class PatchFormat(
    FormatBase, ABC,
    meta=_PatchMeta,
    base=True,
):
    '''Base class for all patch formats, providing detection only.

       Formats that can only be detected subclass this class directly.
       They are registered and detected like any other patch format, but
       constructing one raises UnreadablePatch, and their metadata has
       `read` set to False. Formats that can be read subclass Patch
       instead, which sets `read` to True.'''
    __slots__ = ()

    META: ClassVar[_PatchMeta]

    def __init__(
        self: Self, patch: Path | FileObjectInfo | _Snapshot, source: ROBinary | None = None,
        *, limits: PatchLimits = DEFAULT_LIMITS,
    ) -> None:
        '''Refuse to load the patch, as the format can only be detected.

           Patch overrides this to load the patch.'''
        raise UnreadablePatch(f'{self.META.name} files can be detected but not read')

    @classmethod
    def __init_subclass__(
        cls: type[PatchFormat],
        /, *,
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            meta=_PatchMeta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            **kwargs,
        )

    @classmethod
    def _match_format(
        cls: type[PatchFormat],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        '''Match the file extension, ignoring case.

           Numbered softpatch slot extensions, such as `.ips1` to `.ips9`,
           also match.

           If `ignore_extensions` is True, returns FormatMatch.NO_MATCH.'''
        if ignore_extensions:
            return FormatMatch.NO_MATCH

        path = file if isinstance(file, Path) else file.path
        suffix = path.suffix.lower()

        for ext in cls.META.file_extensions:
            if suffix == ext or (suffix[:-1] == ext and suffix[-1] in '123456789'):
                return FormatMatch.EXTENSION_MATCH

        return FormatMatch.NO_MATCH


class Patch(
    PatchFormat, ObjectInfo, ROFileBase, ABC,
    base=True,
):
    '''Abstract base class for patch formats that can be read.

       Constructing a patch copies the patch data into temporary
       storage owned by the patch, available to subclasses as
       `self.storage`, with the size of the copied data in
       `self._patch_size`. The constructor then calls `_parse()` to
       read the stored data and `_attach()` to perform any checks that
       depend on the source file, which is available as `self._source`.
       Subclasses MUST read patch data only from the storage.

       A patch never keeps or closes the file it was constructed from.
       A file opened from a path is closed once its data has been
       copied, and the read position of the file of a FileObjectInfo is
       restored after copying. If construction fails, the storage is
       closed before the exception propagates.

       The resource limits passed to the constructor are available as
       `self._limits`. The size of the patch data is always checked
       against `max_patch_size`; subclasses apply the remaining limits.

       Patches provide a minimal file-like interface which returns data
       from the `source` file as if the patch had been applied to it.

       The current file offset for the file-like API is stored in the
       self._offset property for access by subclasses implementing the
       read() and seek() methods.

       The attached source is verified once, on the first read() or
       conversion, and the result is cached for the lifetime of the
       patch. Callers MUST NOT modify an attached source after that.'''
    __slots__ = (
        '_limits',
        '_name',
        '_offset',
        '_patch_size',
        '_path',
        '_size',
        '_source',
        '_source_size',
        '_source_verified',
        '_storage',
        '_storage_lock',
        '_temp',
        '_temp_populated',
    )

    META: ClassVar[_PatchMeta]

    def __init__(
        self: Self, patch: Path | FileObjectInfo | _Snapshot, source: ROBinary | None = None,
        *, limits: PatchLimits = DEFAULT_LIMITS,
    ) -> None:
        if not isinstance(patch, _Snapshot) and self._match_format(patch) <= FormatMatch.NO_MATCH:
            raise InvalidPatch

        self._limits = limits
        self._source = source
        self._source_verified = False
        self._offset = 0
        self._temp: SpooledCompressedTempFile | None = None
        self._temp_populated = False
        self._storage: RWBinaryFile = SpooledCompressedTempFile()
        self._storage_lock = RLock()
        _STORAGE_LOCKS[self._storage] = self._storage_lock

        try:
            if isinstance(patch, _Snapshot):
                self._path = patch.path
                self._name: str | Path = patch.name
                self._store(patch.stream, patch.size)
            elif isinstance(patch, Path):
                self._path = patch

                with patch.open('rb') as stream:
                    self._name = stream.name
                    self._store(stream)
            else:
                self._path = patch.path
                self._name = patch.file.name
                position = patch.file.tell()

                try:
                    self._store(patch.file)
                finally:
                    patch.file.seek(position)

            self._source_size = file_size(source) if source is not None else None
            self._size = self._source_size
            self._parse()
            self._attach()
        except BaseException:
            self._storage.close()
            raise

    def _store(self: Self, stream: ROBinary, size: int | None = None) -> None:
        '''Copy the first size bytes of stream, or all of it, into the storage, enforcing the patch size limit.'''
        size = file_size(stream) if size is None else size
        check_limit(size, self._limits.max_patch_size, f'{self.META.id.upper()} patch')

        for offset in range(0, size, 65536):
            write_all(self._storage, read_at(stream, offset, min(65536, size - offset)))

        self._patch_size = size

    @abstractmethod
    def _parse(self: Self) -> None:
        '''Read and validate the patch data in the storage.

           Raises InvalidPatch if the data is not a valid patch.'''

    def _attach(self: Self) -> None:
        '''Check the attached source file after parsing.

           Called even when no source is attached. Raises InvalidSource
           if the source cannot be used with the patch. The default
           implementation does nothing.'''

    @property
    def storage(self: Self) -> RWBinaryFile:
        '''The temporary storage holding the patch data.'''
        return self._storage

    @classmethod
    def __init_subclass__(
        cls: type[Patch],
        /, *,
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            read=True,
            **kwargs,
        )

    @abstractmethod
    def __eq__(self: Self, other: Any) -> bool:
        '''Patch subclasses must implement equality checking.

           The equality check should be based on the processed state
           of the data loaded from the patch file, not the patch file
           itself. The source file should _not_ be included in the
           equality check.'''

    @abstractmethod
    def __hash__(self: Self) -> int:
        '''Patch subclasses must implement hash support that is consistent with their equality check.'''

    def with_source(self: Self, source: ROBinary) -> Self:
        '''Return a new Patch object for the current patch attached to the specified source file.

           The new patch is constructed from this patch's stored copy of
           the patch data with the same limits, so it does not depend on
           the original patch file. Subclasses whose constructors take
           additional arguments MUST override this to pass them on.'''
        self._check_closed()
        return type(self)(self._snapshot(), source, limits=self._limits)

    def _snapshot(self: Self) -> _Snapshot:
        '''Describe the stored patch data for constructing a copy of this patch.'''
        return _Snapshot(stream=self._storage, size=self._patch_size, name=self._name, path=self._path)

    def readable(self: Self) -> bool:
        self._check_closed()
        return self._source is not None

    def seekable(self: Self) -> bool:
        self._check_closed()
        return self._source is not None

    def writable(self: Self) -> bool:
        self._check_closed()
        return False

    def _check_source(self: Self) -> None:
        '''Verify the attached source once, raising InvalidSource on mismatch.

           Only successful verification is cached, so a failed check is
           repeated on the next call.'''
        if self._source is None:
            raise OSError('No source file attached to patch file.')

        if not self._source_verified:
            if not self.verify():
                raise InvalidSource('Source file size or checksum does not match patch.')

            self._source_verified = True

    def _check_closed(self: Self) -> None:
        if self.closed:
            raise ValueError('I/O operation on closed patch')

    def __enter__(self: Self) -> Self:
        self._check_closed()
        return self

    def close(self: Self) -> None:
        try:
            if self._temp is not None:
                self._temp.close()
        finally:
            with self._storage_lock:
                self._storage.close()

    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self._name,
            'format': self.META.name,
            'patched_file_size': self.size,
        }

    @property
    def name(self: Self) -> str | Path:
        return self._name

    @property
    def closed(self: Self) -> bool:
        return self._storage.closed

    @property
    def source(self: Self) -> ROBinary | None:
        return self._source

    @property
    def path(self: Self) -> Path:
        return self._path

    def tell(self: Self) -> int:
        self._check_closed()
        return self._offset

    def seek(self: Self, offset: int, whence: int = os.SEEK_SET, /) -> int:
        self._check_closed()
        if self._source is None:
            raise OSError('No source file attached to patch file.')

        assert self._size is not None

        match whence:
            case os.SEEK_SET:
                new = offset
            case os.SEEK_CUR:
                new = self._offset + offset
            case os.SEEK_END:
                new = self._size + offset
            case _:
                raise OSError(f'Unsupported seek type {whence} for patched file.')

        if new > self._size or new < 0:
            raise IOError('Cannot seek past boundaries of patched file.')

        self._offset = new

        return self._offset

    @property
    def size(self: Self) -> int | None:
        '''Returns the size of the patched file, or None if it isn’t known.'''
        return self._size

    @abstractmethod
    def verify(self: Self, file: ROBinary | None = None) -> bool:
        '''Verify that applying the patch to the given file will work.

           If `file` is None, check against the source file the patch
           object is attached to.

           If the object is not attached to a source file and file is
           `None`, then return False.'''

    @overload
    def apply(self: Self, source: RWBinaryFile, target: None = None) -> None: ...

    @overload
    def apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None: ...

    def apply(self: Self, source: ROBinary | RWBinaryFile, target: RWBinaryFile | None = None) -> None:
        '''Apply the patch to a file.

           If only passed one file object, it must be a writable file which
           will have the patch applied to it in-place.

           If passed two file objects, the patch will be applied to the
           source file, and the output will be written to the target file.

           This uses the _apply() and _apply_in_place() methods for the
           actual implementation.'''
        self._check_closed()
        if target is None or source is target:
            self._apply_in_place(cast(RWBinaryFile, source))
        else:
            self._apply(source, target)

    @abstractmethod
    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        '''Apply the patch to a given source file, and write the modified file to a given target file.'''

    def _apply_in_place(self: Self, source: RWBinaryFile) -> None:
        '''Apply the patch to a given source file in-place.

           By default, this creates a temporary target, runs _apply(),
           then rewrites and truncates the source using bounded transfers
           that handle partial writes.

           Subclasses can provide their own implementation of this method
           to allow for optimized in-place patching.'''
        with SpooledCompressedTempFile() as f:
            self._apply(source, f)
            copy_file_data(f, source, buffer_size=65536, truncate=True)

    def _read(self: Self, size: int, /) -> bytes:
        '''Actual implementation of reading data for read().

           This method is expected to return the patched data from the
           current location of self._offset up to self._offset + size,
           and update self._offset correctly before returning. It may
           return less than the requested amount of data, though this
           should only be done if returning all the requested data is
           not possible.

           Patch.read() will call this method if and only if:
           - The patch instance actually has a source file attached to it.
           - The Patch.verify() method has passed on the source file. This
             is checked once and then cached for the lifetime of the patch.
           - The size argument for Patch.read() is not 0.

           The size argument will always be >= 1, and will also always
           be no larger than the amount of data remaining in the file.

           The default implementation uses _apply() to create a
           temporary file with the patch applied, then reads the data
           from that.'''
        assert self._source is not None

        if not self._temp_populated:
            self._populate(None)

        assert self._temp is not None
        self._temp.seek(self._offset)
        result = self._temp.read(size)
        self._offset += len(result)
        return result

    def _populate(self: Self, wrap: Callable[[RWBinaryFile], RWBinaryFile] | None) -> None:
        '''Apply the patch to the attached source, filling the temporary file used by the default _read().'''
        assert self._source is not None

        if self._temp is None:
            self._temp = SpooledCompressedTempFile()

        # Discard anything left by an earlier application that failed.
        self._temp.seek(0)
        self._temp.truncate()
        self._apply(self._source, self._temp if wrap is None else wrap(self._temp))
        self._temp_populated = True

    @property
    def requires_application(self: Self) -> bool:
        '''Whether reading the patched data will first apply the whole patch.

           This is True when the format reads through the default
           _read() implementation and the patch has not yet been applied
           to its temporary file, so that the first read will take as
           long as applying the patch.'''
        return type(self)._read is Patch._read and not self._temp_populated

    def populate(self: Self, wrap: Callable[[RWBinaryFile], RWBinaryFile] | None = None) -> None:
        '''Apply the whole patch now if reading the patched data would require it.

           Does nothing when `requires_application` is False. Otherwise,
           the patch is applied to the attached source, which is verified
           first, and the result is kept for later reads. If `wrap` is
           given, it is called with the temporary file the result is
           written to, and the patch is written to the file it returns
           instead, which MUST forward every operation to the file it
           was given; this lets callers observe the application.

           Raises OSError if no source is attached, and InvalidSource if
           the source does not match the patch.'''
        self._check_closed()
        if not self.requires_application:
            return

        self._check_source()
        self._populate(wrap)

    def read(self: Self, size: int | None = -1, /) -> bytes:
        '''Read data from the source file as if it had the patch applied.'''
        self._check_closed()
        self._check_source()

        assert self._size is not None

        if size is None or size < 0:
            size = self._size - self._offset
        else:
            size = min(self._size - self._offset, size)

        if size == 0:
            return b''

        return self._read(size)


class CreatablePatch(
    Patch, ABC,
    base=True,
):
    '''Mixin for patch formats which support patch creation.'''
    __slots__ = ()

    @classmethod
    def __init_subclass__(
        cls: type[CreatablePatch],
        /, *,
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        generate_flags: frozendict[str, GenerateFlag] = frozendict(),
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            create=True,
            generate_flags=generate_flags,
            **kwargs,
        )

    @classmethod
    def check_flags(cls: type[CreatablePatch], flags: Mapping[str, bool | int]) -> frozendict[str, bool | int]:
        '''Validate generation flags against those declared by the format.

           Returns the flags with defaults filled in for those not given.
           Raises ValueError for flags the format does not declare, or
           values that are not exactly of the declared type.'''
        declared = cls.META.generate_flags
        ret = {name: flag.default for name, flag in declared.items()}

        for name, value in flags.items():
            if name not in declared:
                raise ValueError(f'Unknown flag {name!r} for {cls.META.id} patches')

            if type(value) is not declared[name].type:
                raise ValueError(f'Flag {name!r} for {cls.META.id} patches must be of type {declared[name].type.__name__}')

            ret[name] = value

        return frozendict(ret)

    @staticmethod
    @abstractmethod
    def generate(source: ROBinary, target: ROBinary, flags: Mapping[str, bool | int] = frozendict()) -> bytes:
        '''Generate a patch for the given source and target file.

           Produces a bytestring containing the patch data.

           The `flags` parameter is an arbitrary dictionary of
           supplementary parameters for patch generation.

           Patch formats that support generating patches must override
           this method. Implementations SHOULD report their progress
           through the target with `report_generated()` or the observer
           returned by `generation_observer()`, as described for
           `observe_generation()`.

           The default implementation returns NotImplemented.'''

    @classmethod
    def convert(cls: type[CreatablePatch], patch: Patch, flags: Mapping[str, bool | int] = frozendict()) -> bytes:
        '''Convert a patch to the current patch format.

           The source patch is specified as a Patch object.

           The `flags` parameter has the same functional meaning as for
           the generate() method.

           Produces a bytes object containing the patch data.

           The default implementation passes the Patch object’s source
           file and the Patch object itself as the source and target
           files for the class’s generate() function.

           Subclasses may choose to provide an alternative implementation
           that is more optimal for certain source patch types.'''
        patch._check_source()
        assert patch.source is not None

        return cls.generate(patch.source, patch, flags)
