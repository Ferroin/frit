# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility classes and functions for frit.'''

import errno
import io
import logging
import os

from annotationlib import Format
from collections.abc import Mapping
from contextlib import contextmanager, nullcontext, suppress
from contextvars import ContextVar
from threading import Lock, RLock
from typing import TYPE_CHECKING, Any, Final, NoReturn, Protocol, Self, TypeGuard, cast
from weakref import WeakKeyDictionary
lazy import functools
lazy import inspect
lazy import stat
lazy import sys
lazy import warnings
lazy import weakref

lazy from importlib import import_module
lazy from uuid import uuid4
lazy from zlib import crc32_combine

from .types.exceptions import FRITException
lazy from .types.warnings import APIWarning

if TYPE_CHECKING:
    from collections.abc import Buffer, Callable, Iterable, Iterator
    from contextlib import AbstractContextManager
    from io import BufferedReader
    from pathlib import Path
    from types import EllipsisType
    from typing import BinaryIO

    from .types.file import ROBinary, WRBinary, WRBinaryFile
    from .types.warnings import FRITWarning

_LOGGER: Final = logging.getLogger(__name__)

#: The directory of frit.core, for the `skip_file_prefixes` argument of `warnings.warn()`, so that warnings refer to external code.
CORE_PREFIX: Final = os.path.join(os.path.dirname(os.path.abspath(__file__)), '')

# Modules that call code of frit.core for external code are skipped as well: contextlib runs what follows the `yield` of a context manager,
# and collections.abc provides the methods of registries that are not overridden, such as items().
_SKIPPED_PREFIXES: Final = (CORE_PREFIX, contextmanager.__code__.co_filename, Mapping.get.__code__.co_filename)

type PathFingerprint = tuple[Path, int, int, int, int, int] | None
type PathDependency = tuple[Path, PathFingerprint]

# The dependencies being recorded by the innermost track_path_dependencies() block of the current context, if any.
_PATH_DEPENDENCIES: Final[ContextVar[set[PathDependency] | None]] = ContextVar('frit_path_dependencies', default=None)


def warn_with_cause(
    message: str, category: type[FRITWarning], cause: Exception | None = None, *, skip_file_prefixes: tuple[str, ...] = (),
) -> None:
    '''Emit a warning that refers to the first caller outside of `frit.core` and of files starting with `skip_file_prefixes`.

       The exception that caused the problem is attached to the warning as
       its `__cause__`, so that its traceback is available to whatever
       handles the warning. Python does not show it by default, so the
       message should describe it as well.'''
    warning = category(message)
    warning.__cause__ = cause
    warnings.warn(warning, skip_file_prefixes=(*_SKIPPED_PREFIXES, *skip_file_prefixes))


def is_power_of_two(v: int) -> bool:
    '''Return True if the integer is an exact power of two.'''
    if v <= 0:
        return False

    return (v & (v - 1)) == 0


def bytes_to_iec(b: int) -> str:
    '''Convert bytes to a human readable string with IEC units.'''
    factors: Final = frozendict({
        1: 'B',
        2 ** 10: 'KiB',
        2 ** 20: 'MiB',
        2 ** 30: 'GiB',
        2 ** 40: 'TiB',
        2 ** 50: 'PiB',
        2 ** 60: 'EiB',
    })

    if not isinstance(b, int):
        raise TypeError('argument must be integer')

    if b < 0:
        raise ValueError('argument must be a >= 0')

    factor = 1

    for f in factors:
        if f > b:
            break

        factor = f

    return f'{b / factor:.3f} {factors[factor]}'


# On Windows, zlib.crc32_combine() only accepts lengths that fit into 32 bits with a sign.
_MAX_CRC32_LENGTH: Final = 2 ** 30


def combine_crc32(first: int, second: int, length: int) -> int:
    '''Return the CRC32 of two pieces of data in a row, from the CRC32 of each and the `length` in bytes of the second.

       Unlike `zlib.crc32_combine()`, this supports any length on every
       platform. Raises ValueError if the length is negative.'''
    if length < 0:
        raise ValueError(f'The length must not be negative: {length}')

    # Combining with a CRC32 of 0 only moves the first one ahead, so the second one is added with the last step.
    while length > _MAX_CRC32_LENGTH:
        first = crc32_combine(first, 0, _MAX_CRC32_LENGTH)
        length -= _MAX_CRC32_LENGTH

    return crc32_combine(first, second, length)


# The largest soft limit on open files that macOS accepts, which is lower than its unlimited hard limit.
_DARWIN_OPEN_MAX: Final = 10240


def raise_open_file_limit() -> int | None:
    '''Raise the soft limit on the number of files the process can have open to its hard limit.

       Frontends SHOULD call this when they start, as reading many
       databases from a disk cache at once keeps a file open for each of
       them, which can exceed the soft limit of 1024 that many systems
       set by default. Worker processes started afterwards inherit the
       raised limit.

       If the hard limit is unlimited and cannot be set as the soft limit,
       as on macOS, the largest finite limit that macOS accepts is tried
       instead. The soft limit is never lowered, and a limit that cannot be
       raised is left as it was.

       Returns the soft limit in effect afterwards, which is
       resource.RLIM_INFINITY if there is none, or None on platforms
       without resource limits, such as Windows.'''
    if sys.platform == 'win32':
        return None

    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)

    if soft == resource.RLIM_INFINITY:
        return soft

    # RLIM_INFINITY is not ordered consistently with finite limits on every platform, so it is never compared with them.
    unlimited = hard == resource.RLIM_INFINITY

    for limit in (hard, _DARWIN_OPEN_MAX) if unlimited else (hard,):
        if limit != resource.RLIM_INFINITY and limit <= soft:
            continue

        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (limit, hard))
        except (OSError, ValueError) as exc:
            _LOGGER.debug(f'Could not raise the limit on open files to {limit}: {exc}')
            continue

        _LOGGER.debug(f'Raised the limit on open files from {soft} to {limit}')
        return limit

    return soft


def has_extension(name: str, extensions: Iterable[str]) -> bool:
    '''Check whether a file name ends with one of the given extensions, without regard to case.

       Each extension includes its leading dot and may consist of more
       than one part, such as '.p8.png'. A name that consists of nothing
       but an extension, such as '.nes', does not have that extension.'''
    lowered = name.lower()

    return any(tuple(map(lambda x: len(lowered) > len(x) and lowered.endswith(x.lower()), extensions)))


def file_size(file: ROBinary) -> int:
    '''Determine the size of a file.'''
    with preserve_stream_position(file):
        return file.seek(0, os.SEEK_END)


# Signatures are cached only for as long as their callables exist.
_SIG_CACHE: Final[WeakKeyDictionary[Callable, dict[Format, inspect.Signature]]] = WeakKeyDictionary()
_SIG_CACHE_LOCK: Final = Lock()


def get_sig(c: Callable, *, annotation_format: Format = Format.VALUE) -> inspect.Signature:
    '''Get a cached signature in the requested annotation format.

       VALUE retains inspect.signature() behavior for type inference.
       STRING permits inspecting arity without evaluating annotations.

       The cache does not keep callables alive. Callables that do not
       support weak references are inspected on every call.'''
    try:
        with _SIG_CACHE_LOCK:
            cached = _SIG_CACHE.get(c, {}).get(annotation_format)
    except TypeError:
        return inspect.signature(c, annotation_format=annotation_format)

    if cached is not None:
        return cached

    signature = inspect.signature(c, annotation_format=annotation_format)

    with _SIG_CACHE_LOCK:
        return _SIG_CACHE.setdefault(c, {}).setdefault(annotation_format, signature)


def is_n_adic(c: Callable, n: int) -> bool:
    '''Check that a function takes exactly `n` parameters.'''
    return len(get_sig(c, annotation_format=Format.STRING).parameters) == n


def is_1_adic[T](c: Callable[..., T]) -> TypeGuard[Callable[[Any], T]]:
    '''Type guard to check that a function takes exactly 1 parameter.'''
    return is_n_adic(c, 1)


def is_2_adic[T](c: Callable[..., T]) -> TypeGuard[Callable[[Any, Any], T]]:
    '''Type guard to check that a function takes exactly 2 parameters.'''
    return is_n_adic(c, 2)


def is_3_adic[T](c: Callable[..., T]) -> TypeGuard[Callable[[Any, Any, Any], T]]:
    '''Type guard to check that a function takes exactly 3 parameters.'''
    return is_n_adic(c, 3)


_STREAM_LOCKS: Final[dict[int, tuple[weakref.ReferenceType[object], RLock]]] = {}
# Reentrant, as the callbacks of weak references can run while it is held, during garbage collection.
_STREAM_LOCKS_LOCK: Final = RLock()
_SHARED_STREAM_LOCK: Final = RLock()


def _forget_stream(key: int, ref: weakref.ReferenceType[object]) -> None:
    '''Remove the lock of a stream that no longer exists, unless the identity of the stream has already been reused.'''
    with _STREAM_LOCKS_LOCK:
        entry = _STREAM_LOCKS.get(key)

        if entry is not None and entry[0] is ref:
            del _STREAM_LOCKS[key]


def stream_lock(stream: object) -> RLock:
    '''Return the lock serializing access to `stream` by the objects that read it at their own positions.

       Objects that keep their own position in a stream that other objects
       also read, such as views of parts of a file, MUST hold this lock from
       seeking the stream until they have finished reading at that position,
       so that other threads cannot move the stream in between. The lock is
       reentrant, and the same lock is returned for a stream for as long as
       it exists.

       Streams that do not support weak references all share one lock,
       which serializes their use more broadly than necessary.'''
    key = id(stream)

    with _STREAM_LOCKS_LOCK:
        entry = _STREAM_LOCKS.get(key)

        if entry is not None and entry[0]() is stream:
            return entry[1]

        try:
            ref = weakref.ref(stream, functools.partial(_forget_stream, key))
        except TypeError:
            return _SHARED_STREAM_LOCK

        lock = RLock()
        _STREAM_LOCKS[key] = (ref, lock)
        return lock


@contextmanager
def preserve_stream_position(stream: ROBinary) -> Iterator[None]:
    '''Hold the shared stream lock and restore its cursor when leaving the context.'''
    with stream_lock(stream):
        position = stream.tell()
        try:
            yield
        finally:
            stream.seek(position)


def _stream_position(stream: ROBinary | WRBinary) -> int | None:
    '''Return a restorable stream position, or None for a non-seekable stream.'''
    if not (hasattr(stream, 'seek') and hasattr(stream, 'tell')):
        return None

    try:
        position = stream.tell()
        stream.seek(position, os.SEEK_SET)
    except OSError:
        return None

    return cast(int, position)


def read_exact(file: ROBinary, size: int) -> bytes:
    '''Read a bounded region completely, rejecting premature EOF.'''
    block = file.read(size)

    if len(block) == size:
        return block

    result = bytearray(block)

    while len(result) < size:
        block = file.read(size - len(result))
        if not block:
            raise IOError('Unexpected end of source stream')
        result.extend(block)

    return bytes(result)


def read_bounded(source: ROBinary, count: int) -> bytes:
    '''Read precisely `count` bytes of a record, raising ValueError if the record is truncated.'''
    data = source.read(count)
    if len(data) != count:
        raise ValueError('Truncated record')
    return data


def read_bounded_at(source: ROBinary, offset: int, size: int, limit: int) -> bytes:
    '''Read exactly one bounded extent and restore the stream position.'''
    if offset < 0 or size < 0 or offset + size > limit:
        raise ValueError('Disk extent exceeds its source')
    with preserve_stream_position(source):
        source.seek(offset)
        data = source.read(size)
    if len(data) != size:
        raise ValueError('Truncated disk extent')
    return data


def skip_bounded(source: ROBinary, count: int, end: int) -> None:
    '''Skip `count` bytes of a record, raising ValueError if they extend past `end`.'''
    if source.tell() + count > end:
        raise ValueError('Record extends past the end of its image')
    source.seek(count, 1)


def le_int(data: bytes, offset: int, width: int = 2) -> int:
    '''Read a little-endian unsigned integer of `width` bytes at `offset` in an already validated record.'''
    return int.from_bytes(data[offset:offset + width], 'little')


def iter_chunks(source: ROBinary, end: int, *, aligned: bool = False) -> Iterator[tuple[bytes, int]]:
    '''Yield the tag and size of each chunk with a 4-byte tag and a 32-bit little-endian size up to `end`.

       After each chunk is yielded, `source` is positioned at the start of the next one, which follows the data of the
       chunk, and a padding byte after data of odd size if `aligned` is true. ValueError is raised if a chunk extends
       past `end`.'''
    while source.tell() < end:
        header = read_bounded(source, 8)
        size = le_int(header, 4, 4)
        following = source.tell() + size + (size % 2 if aligned else 0)
        if following > end:
            raise ValueError('Chunk extends past the end of its image')
        yield header[:4], size
        source.seek(following)


def write_all(file: WRBinary, data: bytes, /, *, buffer_size: int = 65536) -> None:
    '''Write every byte, rejecting stalled or invalid writes.

       A non-blocking stream that cannot accept data, indicated by
       write() returning None, raises BlockingIOError with the number of
       bytes written so far.'''
    offset = 0

    if buffer_size < 0:
        buffer_size = len(data)

    while offset < len(data):
        block = data[offset:offset + buffer_size]
        count = cast('int | None', file.write(block))
        if count is None:
            raise BlockingIOError(errno.EAGAIN, 'Target stream would block', offset)
        if count <= 0 or count > len(block):
            raise IOError('Target stream did not accept the requested data')
        offset += count


def _read_ahead(
    stream: ROBinary, *, stop: int | None = None, keep_threads: int = 0,
) -> AbstractContextManager[None]:
    """Enable a stream's optional sequential read-ahead for the duration of a scan."""
    read_ahead = getattr(stream, '_read_ahead', None)
    if read_ahead is None:
        return nullcontext()
    return cast('AbstractContextManager[None]', read_ahead(stop=stop, keep_threads=keep_threads))


def copy_file_data(
    source: ROBinary,
    target: WRBinary,
    /, *,
    source_offset: int | None = 0,
    target_offset: int | None = 0,
    buffer_size: int = -1,
    truncate: bool = False,
    transform: Callable[[bytes], bytes] | None = None,
) -> None:
    '''Copy data from source to target.

       Copy data from source starting at source_offset up to the end
       of the file to target starting at target_offset. The copy will
       be done using a buffer with a size of buffer_size. Each buffer
       will be modified using the specified transform function prior to
       being written out.

       If buffer_size is -1, a sane default will be used.

       If either stream is not seekable, its offset is ignored. Pass None
       for an offset to start at the current position and leave that
       stream advanced without seeking.

       If truncate is True and the target stream has a truncate method,
       it will be called without any arguments after the copy is done
       before possibly restoring the original seek offset for the target
       stream.

       The position of each seekable stream given an explicit offset is
       restored on every exit, including when the copy fails. A failed
       copy does not truncate the target or undo the data already written
       to it. If restoring a position fails while another exception is
       raised, that exception is raised with a note about it.'''
    if buffer_size == -1:
        if transform is not None:
            buffer_size = 128 * 1024
        else:
            buffer_size = 1024 * 1024
    elif buffer_size <= 0:
        raise ValueError('Buffer size must be at least 1.')

    if (source_offset is not None and source_offset < 0) or (target_offset is not None and target_offset < 0):
        raise ValueError('Offsets must be at least 0.')

    # Positions saved for explicit offsets, restored target first on every exit.
    saved: list[tuple[ROBinary | WRBinary, int]] = []
    failure: BaseException | None = None

    try:
        if source_offset is not None:
            scur = _stream_position(source)
            if scur is not None:
                saved.append((source, scur))
                src_sz = source.seek(0, os.SEEK_END)

                if source_offset > src_sz:
                    raise ValueError('Offset is beyond end of source file')

                source.seek(source_offset, os.SEEK_SET)
            elif source_offset != 0:
                warnings.warn(
                    'Non-zero source offset specified for non-seekable source stream.',
                    APIWarning,
                    skip_file_prefixes=(CORE_PREFIX,),
                )

        if target_offset is not None:
            tcur = _stream_position(target)
            if tcur is not None:
                saved.append((target, tcur))
                cast('WRBinaryFile', target).seek(target_offset, os.SEEK_SET)
            elif target_offset != 0:
                warnings.warn(
                    'Non-zero target offset specified for non-seekable target stream.',
                    APIWarning,
                    skip_file_prefixes=(CORE_PREFIX,),
                )

        with _read_ahead(source):
            while buf := source.read(buffer_size):
                if transform is not None:
                    buf = transform(buf)

                write_all(target, buf, buffer_size=buffer_size)

        if truncate and hasattr(target, 'truncate'):
            target.truncate()
    except BaseException as exc:
        failure = exc
        raise
    finally:
        _restore_positions(saved, failure)


def _restore_positions(saved: list[tuple[ROBinary | WRBinary, int]], failure: BaseException | None, /) -> None:
    '''Seek each saved stream back to its position, the most recently saved first.

       Every stream is restored even if restoring another fails. If the
       copy failed with `failure`, restoration errors are attached to it
       as notes. Otherwise the first restoration error is raised.'''
    error: OSError | None = None
    for stream, position in reversed(saved):
        try:
            cast('WRBinaryFile', stream).seek(position, os.SEEK_SET)
        except OSError as exc:
            if failure is not None:
                failure.add_note(f'Restoring the stream position also failed: {exc!r}')
            elif error is None:
                error = exc

    if error is not None:
        raise error


def path_fingerprint(path: Path) -> PathFingerprint:
    '''Identify the on-disk state that cached data about the given path depends on.

       This is the device, inode, mode, size, and modification time of
       the nearest existing path among the given path and its ancestors,
       together with which path that was. For a path within an archive,
       that is the archive file itself. For a path that does not exist,
       it is normally the parent directory, and creating the path changes
       the fingerprint because the path itself then exists.

       A path rewritten in place with the same size within the timestamp
       resolution of the filesystem is not detected, and neither are files
       added to or removed from a directory within it, as file systems such
       as NTFS do not record the size of directories.'''
    candidate = path
    while True:
        try:
            st = os.stat(candidate)
        except OSError:
            parent = candidate.parent
            if parent == candidate:
                return None

            candidate = parent
        else:
            if _windows_directory(st):
                try:
                    st = _directory_handle_stat(candidate)
                except OSError:
                    # The directory cannot be opened, such as for lack of permission, so its listed status is used.
                    pass

            return (candidate, st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns)


def _windows_directory(st: os.stat_result, /) -> bool:
    '''Report whether `st` describes a directory on Windows.'''
    import stat

    return os.name == 'nt' and stat.S_ISDIR(st.st_mode)


def _directory_handle_stat(path: Path, /) -> os.stat_result:
    '''Return the status of a directory, read from an open handle to the directory itself.

       os.stat() can read the status of a directory from the copy kept in
       the listing of its parent directory, which Windows updates lazily, so
       its modification time can stay unchanged for a while after files are
       added to or removed from it. The status of an open handle is current.'''
    winapi = cast('_WinApi', import_module('_winapi'))
    msvcrt = cast('_OsfHandles', import_module('msvcrt'))
    # FILE_READ_ATTRIBUTES, all sharing modes, OPEN_EXISTING, and FILE_FLAG_BACKUP_SEMANTICS, which directories need.
    handle = winapi.CreateFile(os.fspath(path), 0x80, 0x7, 0, 3, 0x02000000, 0)

    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY)
    except BaseException:
        winapi.CloseHandle(handle)
        raise

    try:
        return os.fstat(fd)
    finally:
        os.close(fd)


@contextmanager
def track_path_dependencies() -> Iterator[set[PathDependency]]:
    '''Record the paths whose on-disk state the code run within the block depends on.

       Yields the set of paths recorded by record_path_dependency() in the
       current context while the block runs, each with its fingerprint as
       given by path_fingerprint() when it was recorded. A path may appear
       more than once if it was recorded with different fingerprints. When
       blocks are nested, the paths recorded in an inner block are also
       recorded in the enclosing one when the inner block exits.

       Recording is per context, so paths looked up by other threads are not
       recorded, unless they run in a copy of this context.'''
    dependencies: set[PathDependency] = set()
    token = _PATH_DEPENDENCIES.set(dependencies)

    try:
        yield dependencies
    finally:
        _PATH_DEPENDENCIES.reset(token)
        enclosing = _PATH_DEPENDENCIES.get()

        if enclosing is not None:
            enclosing.update(dependencies)


class ReadErrors:
    '''Whether an error was noted in a track_read_errors() block.

       Instances are shared by the threads that run code within the block
       with its context. `found` only ever changes from False to True, so
       access to it is not synchronized.'''
    __slots__ = ('found',)

    def __init__(self: Self) -> None:
        self.found = False


# The innermost track_read_errors() block of the current context, if any.
_READ_ERRORS: Final[ContextVar[ReadErrors | None]] = ContextVar('frit_read_errors', default=None)


@contextmanager
def track_read_errors() -> Iterator[ReadErrors]:
    '''Note whether the system reports an error when the code run within the block reads a file, even if the code handles it.

       A result found in spite of such an error may be different the next
       time, so it should not be kept. The errors are still raised where
       they occur.

       Errors are noted for files opened with open_shared(), including those
       opened before the block, and in note_read_errors() blocks. Missing
       files are not errors, as they are recorded for
       track_path_dependencies() instead, and neither is damaged data. When
       blocks are nested, an error in an inner block is also noted for the
       enclosing one when the inner block exits.

       Errors are noted per context, so those in other threads are missed,
       unless they run in a copy of this context.'''
    errors = ReadErrors()
    token = _READ_ERRORS.set(errors)

    try:
        yield errors
    finally:
        _READ_ERRORS.reset(token)
        enclosing = _READ_ERRORS.get()

        if enclosing is not None and errors.found:
            enclosing.found = True


def _note_read_error(error: OSError) -> None:
    '''Note an error for track_read_errors() if it is one that the system reported for a file that exists.'''
    errors = _READ_ERRORS.get()

    if errors is not None and error.errno not in (None, errno.ENOENT, errno.ENOTDIR, errno.EISDIR):
        errors.found = True


@contextmanager
def note_read_errors() -> Iterator[None]:
    '''Note errors raised by the block for track_read_errors(), for code that reads files without open_shared().

       An error that was raised because of an OSError, or while handling
       one, is noted as well.'''
    try:
        yield
    except Exception as exc:
        error: BaseException | None = exc
        while error is not None:
            if isinstance(error, OSError):
                _note_read_error(error)
            error = error.__cause__ or error.__context__
        raise


class _SharedFile(io.FileIO):
    '''The unbuffered file behind open_shared(), which notes errors for track_read_errors().

       Instances have a __dict__, as those of io.FileIO do.'''
    __slots__ = ()

    def read(self: Self, size: int | None = -1, /) -> bytes:
        try:
            return super().read(size)
        except OSError as error:
            _note_read_error(error)
            raise

    def readall(self: Self) -> bytes:
        try:
            return super().readall()
        except OSError as error:
            _note_read_error(error)
            raise

    def readinto(self: Self, buffer: Buffer, /) -> int:
        try:
            return cast(int, super().readinto(buffer))
        except OSError as error:
            _note_read_error(error)
            raise


def _open_noting(path: Path | str, opener: Callable[[str, int], int] | None = None) -> BufferedReader:
    '''Open a file for reading as open() does, noting errors for track_read_errors().'''
    try:
        file = _SharedFile(os.fspath(path), 'rb', opener=opener)
    except OSError as error:
        # Windows does not report EISDIR for directories.
        if not os.path.isdir(path):
            _note_read_error(error)
        raise

    try:
        # This is the size that open() uses.
        block_size = cast(int, getattr(file, '_blksize'))
        return io.BufferedReader(file, max(min(block_size, 0x80_0000), io.DEFAULT_BUFFER_SIZE))
    except BaseException:
        file.close()
        raise


def _links_unsupported(error: OSError, /) -> bool:
    '''Return whether a failed hard link failed because the filesystem does not support hard links to the file.'''
    return error.errno in {
        errno.EPERM, errno.EOPNOTSUPP, getattr(errno, 'ENOTSUP', errno.EOPNOTSUPP), errno.ENOSYS, errno.EMLINK, errno.EXDEV,
    }


class _ExclusiveRenameUnsupported(FRITException, OSError):
    '''An exclusive rename is unavailable on the host system or filesystem.'''


def _rename_no_replace(source: str | Path, target: Path, *, dir_fd: int | None = None) -> None:
    '''Atomically rename a file, raising FileExistsError if target exists.'''
    import ctypes

    if sys.platform == 'win32':
        if dir_fd is not None:
            raise NotImplementedError('Rename relative to a directory descriptor is unavailable on Windows')
        rename_path(source, target)
        return

    if sys.platform == 'linux':
        symbol, cwd_fd, flags = 'renameat2', -100, 0x1  # AT_FDCWD, RENAME_NOREPLACE
    elif sys.platform == 'darwin':
        symbol, cwd_fd, flags = 'renameatx_np', -2, 0x4  # AT_FDCWD, RENAME_EXCL
    else:
        raise _ExclusiveRenameUnsupported(errno.ENOSYS, os.strerror(errno.ENOSYS), source, None, target)

    rename = getattr(ctypes.CDLL(None, use_errno=True), symbol, None)
    if rename is None:
        raise _ExclusiveRenameUnsupported(errno.ENOSYS, os.strerror(errno.ENOSYS), source, None, target)
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    fd = cwd_fd if dir_fd is None else dir_fd
    if rename(fd, os.fsencode(source), fd, os.fsencode(target), flags) == 0:
        return

    code = ctypes.get_errno()
    if code in {errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}:
        raise _ExclusiveRenameUnsupported(code, os.strerror(code), source, None, target)
    raise OSError(code, os.strerror(code), source, None, target)


def _check_output_target(target: Path, *, dir_fd: int | None = None, replace: bool = False) -> bool:
    '''Validate the destination and return whether it already exists.'''
    if replace and dir_fd is not None:
        raise ValueError('replace cannot be combined with dir_fd')
    try:
        mode = os.lstat(target, dir_fd=dir_fd).st_mode
    except FileNotFoundError:
        return False
    if not replace or stat.S_ISLNK(mode):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), target)
    if stat.S_ISDIR(mode):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), target)
    return True


def _rename_new_output(source: str | Path, target: Path, *, dir_fd: int | None = None) -> None:
    '''Rename a file to a free name, using an exclusive rename where available.'''
    try:
        _rename_no_replace(source, target, dir_fd=dir_fd)
    except _ExclusiveRenameUnsupported:
        _check_output_target(target, dir_fd=dir_fd)
        os.rename(source, target, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)


def publish_new_output(
    temporary: str | Path, target: Path, *, dir_fd: int | None = None, replace: bool = False,
) -> None:
    '''Publish a closed temporary output file at its final path.

       Both paths MUST be on the same filesystem. When dir_fd is supplied,
       both paths are relative to that open directory. A successful hard
       link leaves the temporary file for the caller to remove.

       By default this raises FileExistsError for an existing destination.
       If hard links and exclusive renames are both unavailable, a rename
       follows a check for an existing destination. Another program that
       creates the destination between the check and the rename can have
       its file replaced.

       With replace=True, publication uses an atomic replacement. Existing
       directories and symbolic links are rejected. This option cannot be
       combined with dir_fd.'''
    if replace:
        _check_output_target(target, dir_fd=dir_fd, replace=True)
        replace_file(temporary, target)
        return
    try:
        if dir_fd is None:
            os.link(temporary, target)
        else:
            os.link(temporary, target, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except OSError as exc:
        if not _links_unsupported(exc):
            raise
        _rename_new_output(temporary, target, dir_fd=dir_fd)


class _WinApi(Protocol):
    '''The parts of the _winapi module used by open_shared(), which type checkers only know of on Windows.'''
    def CreateFile(
        self: Self, name: str, access: int, share: int, security: int, disposition: int, flags: int, template: int, /,
    ) -> int: ...

    def CloseHandle(self: Self, handle: int, /) -> None: ...


class _OsfHandles(Protocol):
    '''The parts of the msvcrt module used by open_shared() and reflink_file(), which type checkers only know of on Windows.'''
    def open_osfhandle(self: Self, handle: int, flags: int, /) -> int: ...

    def get_osfhandle(self: Self, fd: int, /) -> int: ...


def open_shared(path: Path | str) -> BufferedReader:
    '''Open a file for reading in binary mode without preventing other programs from renaming, replacing, or deleting it.

       POSIX systems never prevent this. Python opens files on Windows
       without sharing delete access, so that a file frit holds open, such
       as one kept by the open_file() cache, could not be renamed,
       replaced, or deleted, including by frit itself. On Windows, the file
       is opened with all sharing modes instead.

       Errors that occur when opening or reading the file are noted for
       track_read_errors().'''
    if os.name != 'nt':
        return _open_noting(path)

    winapi = cast('_WinApi', import_module('_winapi'))
    msvcrt = cast('_OsfHandles', import_module('msvcrt'))
    name = os.fspath(path)

    if os.path.isdir(name):
        # Directories cannot be opened as files, which Python reports as IsADirectoryError or PermissionError.
        return _open_noting(path)

    try:
        # GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, OPEN_EXISTING, and FILE_ATTRIBUTE_NORMAL.
        handle = winapi.CreateFile(name, 0x80000000, 0x7, 0, 3, 0x80, 0)
    except OSError as error:
        failure = OSError(error.errno, error.strerror, name, getattr(error, 'winerror', None))
        _note_read_error(failure)
        raise failure from None

    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, 'O_BINARY', 0))
    except BaseException:
        winapi.CloseHandle(handle)
        raise

    # Opening the path with an opener that returns the descriptor keeps the path as the name of the file object.
    return _open_noting(name, lambda _path, _flags: fd)


def read_shared_bytes(path: Path | str) -> bytes:
    '''Read the contents of a file, opened with open_shared().'''
    with open_shared(path) as file:
        return file.read()


def read_shared_text(path: Path | str, encoding: str = 'utf-8', errors: str = 'strict') -> str:
    '''Read the contents of a text file, opened with open_shared(), translating newlines as Path.read_text() does.'''
    with io.TextIOWrapper(open_shared(path), encoding=encoding, errors=errors) as file:
        return file.read()


class _Kernel32(Protocol):
    '''The parts of kernel32 used by _posix_rename(), loaded with ctypes, which type checkers only know of on Windows.'''
    def SetFileInformationByHandle(self: Self, handle: int, information_class: int, information: object, size: int, /) -> int: ...


# The Windows error codes of file systems that do not support renames with POSIX semantics.
_POSIX_RENAME_UNSUPPORTED: Final = frozenset((
    1,  # ERROR_INVALID_FUNCTION
    50,  # ERROR_NOT_SUPPORTED
    87,  # ERROR_INVALID_PARAMETER
))


def _posix_rename(source: Path | str, target: Path | str, replace: bool) -> bool:
    '''Rename source to target on Windows with POSIX semantics, replacing target if `replace` is set.

       Unlike MoveFileExW(), which os.replace() and os.rename() use, this
       succeeds while the target, or a file in a renamed directory, is
       open with shared delete access, as it would on a POSIX system.
       Returns False without renaming anything where the file system does
       not support it.'''
    import ctypes

    winapi = cast('_WinApi', import_module('_winapi'))
    library = getattr(ctypes, 'WinDLL')('kernel32', use_last_error=True)
    set_information = library.SetFileInformationByHandle
    set_information.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
    set_information.restype = ctypes.c_int
    kernel32 = cast('_Kernel32', library)
    source_name = os.fspath(source)
    target_name = os.path.abspath(target)
    # Windows names are counted in UTF-16 code units, which characters outside the BMP use two of.
    encoded = target_name.encode('utf-16-le')
    units = len(encoded) // 2

    class _RenameInfo(ctypes.Structure):
        '''FILE_RENAME_INFO with its Flags member and room for the target name.'''
        __slots__ = ()
        _fields_ = (
            ('Flags', ctypes.c_uint32),
            ('RootDirectory', ctypes.c_void_p),
            ('FileNameLength', ctypes.c_uint32),
            ('FileName', ctypes.c_uint16 * (units + 1)),
        )

    # FILE_RENAME_FLAG_POSIX_SEMANTICS, and FILE_RENAME_FLAG_REPLACE_IF_EXISTS if replacing.
    info = _RenameInfo(0x2 | (0x1 if replace else 0), None, len(encoded))
    ctypes.memmove(info.FileName, encoded, len(encoded))

    try:
        # DELETE, all sharing modes, OPEN_EXISTING, and FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT so that
        # directories and links themselves are renamed.
        handle = winapi.CreateFile(source_name, 0x10000, 0x7, 0, 3, 0x02200000, 0)
    except OSError as error:
        raise OSError(error.errno, error.strerror, source_name, getattr(error, 'winerror', None), target_name) from None

    try:
        # FileRenameInfoEx.
        if kernel32.SetFileInformationByHandle(handle, 22, ctypes.byref(info), ctypes.sizeof(info)):
            return True
        code = cast('int', getattr(ctypes, 'get_last_error')())
    finally:
        winapi.CloseHandle(handle)

    if code in _POSIX_RENAME_UNSUPPORTED:
        return False
    raise OSError(None, cast('str', getattr(ctypes, 'FormatError')(code)), source_name, code, target_name)


def replace_file(source: Path | str, target: Path | str) -> None:
    '''Atomically move source to target, replacing target if it exists, as os.replace() does on POSIX systems.

       On Windows, this succeeds while target is open with shared delete
       access, such as by open_shared(), where os.replace() fails.'''
    if os.name != 'nt' or not _posix_rename(source, target, True):
        os.replace(source, target)


def rename_path(source: Path | str, target: Path | str) -> None:
    '''Rename source to target, which MUST NOT exist.

       On Windows, this raises FileExistsError if target exists, and
       succeeds while a renamed file is open with shared delete access,
       such as by open_shared(). Windows does not allow a directory to be
       renamed while any file in it is open, however it was opened, so
       directories that other code may hold files open in MUST NOT be
       renamed.'''
    if os.name != 'nt' or not _posix_rename(source, target, False):
        os.rename(source, target)


def refuse_existing_path(path: Path) -> None:
    '''Raise FileExistsError if path exists, including as a dangling symbolic link.

       Exclusive creation does not follow a dangling symbolic link on POSIX
       systems, but creates its target on Windows, so this is checked first
       wherever a new file is opened by path.'''
    if os.path.lexists(path):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(path))


class ReflinkUnsupported(FRITException, OSError):
    '''Raised by reflink_file() if the system or the filesystem cannot make a reflink of the file.'''


# The errors of the system calls of Linux and macOS for files that cannot be reflinked, such as those on different filesystems.
_REFLINK_ERRNOS: Final = frozenset((
    errno.EPERM, errno.EXDEV, errno.EINVAL, errno.ENOTTY, errno.ENOSYS, errno.EOPNOTSUPP, getattr(errno, 'ENOTSUP', errno.EOPNOTSUPP),
))

# The same for Windows.
_REFLINK_WINERRORS: Final = frozenset((
    1,  # ERROR_INVALID_FUNCTION
    17,  # ERROR_NOT_SAME_DEVICE
    50,  # ERROR_NOT_SUPPORTED
    87,  # ERROR_INVALID_PARAMETER
    347,  # ERROR_BLOCK_TOO_MANY_REFERENCES
))

# The number of bytes that are shared at once on Windows, which has to be less than 4 GiB and a multiple of any cluster size.
_REFLINK_PIECE: Final = 0x80000000


def _reflink_error(code: int, source: Path, target: Path, /) -> OSError:
    '''Return the exception for an error code of Linux or macOS.'''
    return (ReflinkUnsupported if code in _REFLINK_ERRNOS else OSError)(code, os.strerror(code), str(source), None, str(target))


def _reflink_linux(source: Path, target: Path, /) -> None:
    '''Create target as a reflink with the FICLONE operation, which may leave an empty file if it fails.'''
    fcntl = import_module('fcntl')

    with open_shared(source) as original, open(target, 'xb') as clone:
        try:
            fcntl.ioctl(clone.fileno(), fcntl.FICLONE, original.fileno())
        except OSError as error:
            raise _reflink_error(error.errno or errno.EIO, source, target) from None


def _reflink_darwin(source: Path, target: Path, /) -> None:
    '''Create target as a reflink with clonefile(), giving it the permissions and modification time of a new file.

       clonefile() also copies these from the source, together with flags
       that could prevent the file from being renamed or deleted.'''
    import ctypes

    clonefile = getattr(ctypes.CDLL(None, use_errno=True), 'clonefile', None)
    if clonefile is None:
        raise _reflink_error(errno.ENOSYS, source, target)
    clonefile.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32)
    clonefile.restype = ctypes.c_int

    # clonefile() also copies whole directories, which cannot be opened as files.
    with open_shared(source):
        # The permissions of a new file depend on the umask, which cannot be read without changing it for all threads.
        with open(target, 'xb') as stream:
            mode = stat.S_IMODE(os.fstat(stream.fileno()).st_mode)

        os.unlink(target)

        if clonefile(os.fsencode(source), os.fsencode(target), 0) != 0:
            raise _reflink_error(ctypes.get_errno(), source, target)

    getattr(os, 'chflags')(target, 0)
    os.chmod(target, mode)
    os.utime(target)


def _reflink_windows(source: Path, target: Path, /) -> None:
    '''Create target as a reflink with FSCTL_DUPLICATE_EXTENTS_TO_FILE, which may leave an incomplete file if it fails.'''
    import ctypes

    msvcrt = cast('_OsfHandles', import_module('msvcrt'))
    library = getattr(ctypes, 'WinDLL')('kernel32', use_last_error=True)
    library.DeviceIoControl.argtypes = (
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p,
    )
    library.DeviceIoControl.restype = ctypes.c_int
    library.GetVolumeInformationByHandleW.argtypes = (
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
    )
    library.GetVolumeInformationByHandleW.restype = ctypes.c_int
    library.SetFileInformationByHandle.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
    library.SetFileInformationByHandle.restype = ctypes.c_int

    class _Integrity(ctypes.Structure):
        '''FSCTL_GET_INTEGRITY_INFORMATION_BUFFER, whose first three members are FSCTL_SET_INTEGRITY_INFORMATION_BUFFER.'''
        __slots__ = ()
        _fields_ = (
            ('ChecksumAlgorithm', ctypes.c_uint16),
            ('Reserved', ctypes.c_uint16),
            ('Flags', ctypes.c_uint32),
            ('ChecksumChunkSizeInBytes', ctypes.c_uint32),
            ('ClusterSizeInBytes', ctypes.c_uint32),
        )

    class _Extents(ctypes.Structure):
        '''DUPLICATE_EXTENTS_DATA.'''
        __slots__ = ()
        _fields_ = (
            ('FileHandle', ctypes.c_void_p),
            ('SourceFileOffset', ctypes.c_int64),
            ('TargetFileOffset', ctypes.c_int64),
            ('ByteCount', ctypes.c_int64),
        )

    def fail(code: int) -> NoReturn:
        message = cast('str', getattr(ctypes, 'FormatError')(code))
        kind = ReflinkUnsupported if code in _REFLINK_WINERRORS else OSError
        raise kind(None, message, str(source), code, str(target))

    def check(result: int) -> None:
        if not result:
            fail(cast('int', getattr(ctypes, 'get_last_error')()))

    def control(
        handle: int, code: int, data: ctypes.Structure | ctypes.c_uint8 | None, size: int = 0, result: ctypes.Structure | None = None,
    ) -> None:
        returned = ctypes.c_uint32()
        check(library.DeviceIoControl(
            handle, code, None if data is None else ctypes.byref(data), size, None if result is None else ctypes.byref(result),
            0 if result is None else ctypes.sizeof(result), ctypes.byref(returned), None,
        ))

    with open_shared(source) as original, open(target, 'x+b') as clone:
        original_stat = os.fstat(original.fileno())

        if original_stat.st_dev != os.fstat(clone.fileno()).st_dev:
            fail(17)

        original_handle, clone_handle = msvcrt.get_osfhandle(original.fileno()), msvcrt.get_osfhandle(clone.fileno())
        volume_flags = ctypes.c_uint32()
        check(library.GetVolumeInformationByHandleW(clone_handle, None, 0, None, None, ctypes.byref(volume_flags), None, 0))

        # Without FILE_SUPPORTS_BLOCK_REFCOUNTING, an empty file would seem to work, as there is nothing to share.
        if not volume_flags.value & 0x08000000:
            fail(50)

        # Setting the length of a file that is not sparse takes up as much space as its data, which sharing does not free at once.
        # Sparse files can also only share data with other sparse files.
        control(clone_handle, 0x900C4, None)  # FSCTL_SET_SPARSE

        # Files can only share data if both or neither have checksums.
        integrity, clone_integrity = _Integrity(), _Integrity()
        control(original_handle, 0x9027C, None, 0, integrity)  # FSCTL_GET_INTEGRITY_INFORMATION
        control(clone_handle, 0x9027C, None, 0, clone_integrity)

        if integrity.ChecksumAlgorithm != clone_integrity.ChecksumAlgorithm:
            control(clone_handle, 0x9C280, integrity, 8)  # FSCTL_SET_INTEGRITY_INFORMATION

        size, cluster = original_stat.st_size, integrity.ClusterSizeInBytes
        end = ctypes.c_int64(size)
        check(library.SetFileInformationByHandle(clone_handle, 6, ctypes.byref(end), ctypes.sizeof(end)))  # FileEndOfFileInfo

        for offset in range(0, size, _REFLINK_PIECE):
            # The last piece has to end with a whole cluster, although this is after the end of the file.
            count = -(-min(_REFLINK_PIECE, size - offset) // cluster) * cluster
            extents = _Extents(original_handle, offset, offset, count)
            control(clone_handle, 0x98344, extents, ctypes.sizeof(extents))  # FSCTL_DUPLICATE_EXTENTS_TO_FILE

        if not getattr(original_stat, 'st_file_attributes', 0) & 0x200:  # FILE_ATTRIBUTE_SPARSE_FILE
            # The file is complete, and being marked as sparse does no harm if this cannot be undone.
            with suppress(OSError):
                control(clone_handle, 0x900C4, ctypes.c_uint8(0), 1)


def reflink_file(source: Path, target: Path) -> None:
    '''Create target, which MUST NOT exist, as a reflink of the file source.

       The two files share their storage until one of them is changed. The
       new file has the permissions and the modification time of any other
       new file, rather than those of source. On macOS, it also gets the
       extended attributes and the access control list of source.

       Raises ReflinkUnsupported if this is not possible, such as if the
       files are on different filesystems, if the filesystem has no
       reflinks, or on systems other than Linux, macOS, and Windows. This
       is also the case for an empty file, although there is nothing to
       share. Other errors are raised as OSError. target does not exist
       after an error, unless it existed before, which raises
       FileExistsError.'''
    refuse_existing_path(target)

    if sys.platform == 'linux':
        create = _reflink_linux
    elif sys.platform == 'darwin':
        create = _reflink_darwin
    elif sys.platform == 'win32':
        create = _reflink_windows
    else:
        raise _reflink_error(errno.ENOSYS, source, target)

    try:
        create(source, target)
    except FileExistsError:
        # Another program created the file after the check.
        raise
    except BaseException:
        with suppress(FileNotFoundError):
            os.unlink(target)
        raise


@contextmanager
def new_output(target: Path, *, dir_fd: int | None = None, replace: bool = False) -> Iterator[BinaryIO]:
    '''Write a temporary file beside target and publish it on successful exit.

       The stream supports reads, writes, and seeks. The temporary file is
       removed on exit. When supplied, dir_fd anchors all operations to an
       open directory and target MUST be a single filename.

       The rules for existing destinations and replace apply as in
       publish_new_output(). If hard links and exclusive renames are both
       unavailable, another program can create a file after the destination
       is checked and have it replaced by the subsequent rename.'''
    _check_output_target(target, dir_fd=dir_fd, replace=replace)

    temporary = target.with_name(f'.frit-{uuid4().hex}')
    fd = os.open(temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o666, dir_fd=dir_fd)
    try:
        with os.fdopen(fd, 'w+b') as stream:
            yield stream
        publish_new_output(temporary, target, dir_fd=dir_fd, replace=replace)
    finally:
        try:
            os.unlink(temporary, dir_fd=dir_fd)
        except FileNotFoundError:
            pass


@contextmanager
def set_aside_outputs() -> Iterator[Callable[[Path], bool]]:
    '''Temporarily move existing outputs aside before replacing them.

       Call the yielded function once per path, just before publishing
       its replacement. It returns whether an existing file was moved to
       a .frit-backup-* path in the same directory. The caller MUST
       coordinate other writers to the paths it sets aside.

       On success, delete the backups. If the block raises, restore each
       original atomically in reverse order, replacing any output that
       took its place. The caller manages outputs that had no
       original.

       If a restore or backup deletion fails, attempt the remaining
       operations and raise an ExceptionGroup containing the OSError
       instances. Failed restores keep the backup and any replacement
       in place. Failed deletions keep the backup. When rollback fails,
       the exception from the block is the group's context.'''
    backups: dict[Path, Path] = {}

    def set_aside(target: Path) -> bool:
        target = target.absolute()
        if target in backups:
            raise ValueError(f'Output already set aside for replacement {target}')
        if not _check_output_target(target, replace=True):
            return False

        prefix = f'.frit-backup-{uuid4().hex}'
        backup = target.with_name(f'{prefix}-{target.name}')
        try:
            _rename_new_output(target, backup)
        except OSError as error:
            # Windows can report either ERROR_INVALID_NAME or a filename length error.
            if error.errno != errno.ENAMETOOLONG and getattr(error, 'winerror', None) not in {123, 206}:
                raise
            backup = target.with_name(prefix)
            _rename_new_output(target, backup)
        backups[target] = backup
        return True

    try:
        yield set_aside
    except BaseException:
        errors = []
        for target, backup in reversed(backups.items()):
            try:
                replace_file(backup, target)
            except OSError as error:
                error.add_note(f'Could not restore {target} from {backup}')
                errors.append(error)
        if errors:
            raise ExceptionGroup('Could not restore all outputs', errors)
        raise
    else:
        errors = []
        for backup in backups.values():
            try:
                backup.unlink()
            except OSError as error:
                errors.append(error)
        if errors:
            raise ExceptionGroup('Could not remove all output backups', errors)


def staged_outputs(directory: Path, primary: str | None = None) -> tuple[str, ...]:
    '''Return the names of the regular files directly in a directory, sorted, but with that of the primary file last if there is one.'''
    names = sorted(path.name for path in directory.iterdir() if path.name != primary and stat.S_ISREG(path.lstat().st_mode))
    return tuple(names) if primary is None else (*names, primary)


def publish_outputs(
    directory: Path, target: Path, primary: str | None = None, *, set_aside: Callable[[Path], bool] | None = None,
) -> tuple[Path, ...]:
    '''Publish the finished files in a temporary directory together in the directory `target`, and return their final paths.

       The files are those given by staged_outputs(). Both directories MUST
       be on the same filesystem. The file named `primary` is published
       last, so that the set is complete if it exists. If a file cannot be
       published, those published before it are deleted.

       By default, FileExistsError is raised before anything is published
       if any of the paths exists. To replace existing files, pass the
       function yielded by set_aside_outputs() as `set_aside`. It is then
       called for all paths first, starting with the primary file, so that
       a set that is only partly replaced never looks complete. Existing
       directories and symbolic links are still rejected. The old files
       are restored when the context of set_aside_outputs() ends with an
       error.

       The caller removes the temporary directory, which may still hold
       some of the files.'''
    names = staged_outputs(directory, primary)
    targets = tuple(target / name for name in names)

    for path in targets:
        _check_output_target(path, replace=set_aside is not None)

    published: list[Path] = []

    try:
        if set_aside is not None:
            for path in reversed(targets):
                set_aside(path)

        for name, path in zip(names, targets, strict=True):
            publish_new_output(directory / name, path)
            published.append(path)
    except BaseException:
        for path in published:
            path.unlink(missing_ok=True)
        raise

    return targets


def record_path_dependency(path: Path, fingerprint: PathFingerprint | EllipsisType = ...) -> None:
    '''Record that the code running depends on the on-disk state of a path, for track_path_dependencies().

       `fingerprint` is the fingerprint the state was read under, as given
       by path_fingerprint(), which is called to obtain it if it is not
       given. Nothing is recorded outside of a track_path_dependencies()
       block.'''
    dependencies = _PATH_DEPENDENCIES.get()

    if dependencies is not None:
        dependencies.add((path, path_fingerprint(path) if fingerprint is ... else fingerprint))


def path_dependencies_unchanged(dependencies: Iterable[PathDependency]) -> bool:
    '''Whether every path among dependencies recorded by track_path_dependencies() still has its recorded fingerprint.'''
    return all(path_fingerprint(path) == fingerprint for path, fingerprint in dependencies)


__all__: Final = (
    'bytes_to_iec',
    'combine_crc32',
    'copy_file_data',
    'file_size',
    'get_sig',
    'has_extension',
    'is_1_adic',
    'is_2_adic',
    'is_3_adic',
    'is_n_adic',
    'is_power_of_two',
    'iter_chunks',
    'le_int',
    'open_shared',
    'path_dependencies_unchanged',
    'refuse_existing_path',
    'rename_path',
    'replace_file',
    'new_output',
    'note_read_errors',
    'path_fingerprint',
    'publish_new_output',
    'publish_outputs',
    'PathDependency',
    'PathFingerprint',
    'read_bounded',
    'read_exact',
    'ReadErrors',
    'read_shared_bytes',
    'read_shared_text',
    'record_path_dependency',
    'ReflinkUnsupported',
    'reflink_file',
    'set_aside_outputs',
    'skip_bounded',
    'staged_outputs',
    'stream_lock',
    'track_path_dependencies',
    'track_read_errors',
    'write_all',
    'raise_open_file_limit',
    'preserve_stream_position',
    'warn_with_cause',
)
