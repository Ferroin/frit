# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The disk cache of files submitted to the frit MCP server.

   Tools receive files as Base64 text, which is decoded into a file in the
   cache so that it can be opened by path, and the file is kept after the
   call so that later calls with the same file reuse it, together with the
   caches of frit.core that are keyed on paths, such as that of
   open_file(). The cache is shared by every thread and process using the
   same directory, including the worker processes of a server, and other
   servers configured to use it.

   The cache directory holds one subdirectory for each submitted file,
   named after the hexadecimal SHA-256 digest of the Base64 text of the
   file and its sanitized filename, so that finding a stored file does not
   require decoding the data. Identical contents that are encoded
   differently are stored separately, which is harmless. Each subdirectory
   holds only the file, under its sanitized filename, so that the name a
   file was submitted with is kept for format detection. A set of files
   submitted together, such as a CUE sheet and its track files, is stored
   the same way in one subdirectory holding every file of the set, named
   after a digest of the names and Base64 digests of all of them, and is
   stored, used and evicted as one entry. Files are never
   modified once stored, so a reused path always holds the submitted data.
   The modification time of each subdirectory records when it was last
   used, which is updated when a call starts and ends using it.

   Files are decoded into a subdirectory named `tmp-` followed by a random
   hexadecimal string, which is then renamed into place, so that no file is
   ever observed partially written.

   An advisory lock on `cache.lock` serializes all changes to the cache
   directory, and every lookup, between all threads and processes using it.
   Each subdirectory also has a lock file next to it, named after it with
   `.lock` appended. Calls using a stored file hold a shared lock on it
   while they do, and the writer of a temporary subdirectory holds an
   exclusive one until it is renamed or removed. Subdirectories are only
   deleted while their lock can be taken exclusively, so stored files are
   never deleted while a call uses them, and temporary subdirectories are
   only deleted once their writer is gone. These locks are only taken
   while `cache.lock` is held, so that they cannot be taken on a lock file
   that is being deleted.

   The cache is limited in the number of files it keeps and their total
   size. The least recently used files that are not in use are deleted
   whenever the limits are exceeded, after a file is stored and after each
   call using a file returns. Files in use are kept even if this exceeds
   the limits, and are deleted once no longer used if the limits are still
   exceeded then.'''

import contextlib
import re

from typing import TYPE_CHECKING
lazy import base64
lazy import hashlib
lazy import os
lazy import shutil
lazy import stat
lazy import uuid

lazy from pathlib import Path

lazy from frit.core.filelock import FileLock
lazy from frit.core.util import replace_file
lazy from mcp.server.mcpserver.exceptions import ToolError

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Iterator, Mapping
    from typing import Final, Self

    from frit.config import Config

#: Number of Base64 characters decoded at once by decode_chunks() and hashed at once by text_digest(), which MUST be a multiple of
#: four.
DECODE_CHUNK_SIZE: Final = 4 << 20
#: Name of the lock file serializing changes to the cache directory.
LOCK_FILE: Final = 'cache.lock'
#: Suffix of the lock files next to the subdirectories of the cache directory.
DIR_LOCK_SUFFIX: Final = '.lock'
#: Prefix of the temporary subdirectories that files are decoded into.
TEMP_PREFIX: Final = 'tmp-'

_ENTRY_RE: Final = re.compile(r'[0-9a-f]{64}')
_TEMP_RE: Final = re.compile(rf'{TEMP_PREFIX}[0-9a-f]{{32}}')


def decode_chunks(data: str) -> Iterator[bytes]:
    '''Decode a Base64 string in chunks, never holding the whole decoded data in memory.

       This accepts exactly the input base64.b64decode() accepts with
       `validate=True`. Padding is only valid in the last chunk, since
       nothing may follow it.'''
    for start in range(0, len(data), DECODE_CHUNK_SIZE):
        chunk = data[start:start + DECODE_CHUNK_SIZE]
        try:
            if '=' in chunk and start + DECODE_CHUNK_SIZE < len(data):
                raise ValueError('Excess data after padding')
            yield base64.b64decode(chunk, validate=True)
        except Exception as e:
            raise ToolError(f'Invalid base64-encoded file data: {e}') from e


def decoded_size(data: str) -> int:
    '''Return the number of bytes valid Base64 `data` decodes to, without decoding it.

       The result for invalid data is an estimate, as such data is rejected
       when it is decoded.'''
    return len(data) // 4 * 3 - (len(data) - len(data.rstrip('=')))


def text_digest(data: str) -> bytes:
    '''Return the SHA-256 digest of the ASCII text of Base64 `data`, encoding it in chunks.

       Text that is not ASCII is rejected, as it cannot be valid Base64.'''
    digest = hashlib.sha256()

    for start in range(0, len(data), DECODE_CHUNK_SIZE):
        try:
            digest.update(data[start:start + DECODE_CHUNK_SIZE].encode('ascii'))
        except UnicodeEncodeError as e:
            raise ToolError(f'Invalid base64-encoded file data: {e}') from e

    return digest.digest()


def safe_filename(filename: str) -> str:
    '''Sanitize filename to a secure basename.'''
    if '\0' in filename:
        raise ToolError('A filename must not contain NUL')
    name = filename.replace('\\', '/').rsplit('/', 1)[-1].strip()
    if not name or name in ('.', '..') or Path(name).name != name:
        raise ToolError('A valid, non-empty filename must be specified')
    return name


def _lock_path(directory: Path) -> Path:
    '''Return the path of the lock file of a subdirectory of the cache, which is next to it.'''
    return directory.with_name(f'{directory.name}{DIR_LOCK_SUFFIX}')


def _delete_dir(directory: Path) -> bool:
    '''Delete a subdirectory of the cache and its lock file, unless its lock is held, returning whether it was deleted.

       The caller MUST hold the lock of the cache, so that no other caller
       can lock the subdirectory once this has.'''
    lock = FileLock(_lock_path(directory))

    if not lock.acquire(blocking=False):
        return False

    try:
        if os.path.isdir(directory) and not os.path.islink(directory):
            shutil.rmtree(directory, ignore_errors=True)
        else:
            # A damaged cache may have a file or link in its place, which is removed without following it.
            with contextlib.suppress(OSError):
                os.unlink(directory)
    finally:
        lock.release()

    if os.path.lexists(directory):
        return False

    with contextlib.suppress(OSError):
        _lock_path(directory).unlink(missing_ok=True)

    return True


def set_filename(filename: str) -> str:
    '''Check that filename is usable unchanged as the name of a file in a submitted set, and return it.

       Files of a set refer to each other by name, so names that would be
       changed by safe_filename() are rejected instead of being changed.'''
    if filename in ('.', '..') or safe_filename(filename) != filename:
        raise ToolError(f'{filename!r} is not a plain filename, as required for each file of a submitted set')
    return filename


def _stored_file(directory: Path, *names: str) -> bool:
    '''Return True if a subdirectory of the cache is a directory holding a regular file for each of `names`.'''
    try:
        return stat.S_ISDIR(os.lstat(directory).st_mode) and all(stat.S_ISREG(os.lstat(directory / name).st_mode) for name in names)
    except OSError:
        return False


def _dir_size(directory: Path) -> int:
    '''Return the total apparent size of the regular files directly in a directory.'''
    total = 0

    with contextlib.suppress(OSError), os.scandir(directory) as it:
        for child in it:
            with contextlib.suppress(OSError):
                if child.is_file(follow_symlinks=False):
                    total += child.stat(follow_symlinks=False).st_size

    return total


def _nearest_existing(path: Path) -> Path:
    '''Return `path` if it exists, or else its nearest existing ancestor.'''
    current = path.absolute()

    while not current.exists() and current.parent != current:
        current = current.parent

    return current


class SubmissionStore:
    '''The disk cache of submitted files in `directory`, as described for this module.

       `max_entries` and `max_disk_usage` limit the number of files kept and
       their total size in bytes, and `max_size` limits the size of each
       submitted file in bytes, or is None for no limit.

       Files are evicted least recently used first, judged by the
       modification times of their subdirectories, which are set by the
       operating system. These times can be coarser than the real time of
       use, and can lag it, by up to a few clock ticks of the kernel, such as
       when Linux records the time of the last tick instead of the current
       time. Files used within a few tens of milliseconds of each other may
       therefore be evicted in either order.

       All methods are safe for concurrent use from multiple threads and
       processes.'''
    __slots__ = ('__directory', '__max_disk_usage', '__max_entries', '__max_size')

    def __init__(self: Self, directory: Path, /, *, max_entries: int, max_disk_usage: int, max_size: int | None = None) -> None:
        self.__directory = directory
        self.__max_entries = max_entries
        self.__max_disk_usage = max_disk_usage
        self.__max_size = max_size

    @classmethod
    def from_config(cls: type[SubmissionStore], config: Config) -> SubmissionStore:
        '''Create the store configured by `config`.

           The default limit on disk usage depends on the size of the
           filesystem holding the cache directory, or the nearest existing
           ancestor of it, at the time this is called.'''
        mcp = config.mcp
        settings = mcp.submission_cache
        directory = settings.cache_path(config.cache)
        disk_usage = settings.disk_usage

        if disk_usage is None:
            disk_usage = settings.max_disk_usage(shutil.disk_usage(_nearest_existing(directory)).total)

        return cls(
            directory,
            max_entries=settings.max_entries(config.concurrency),
            max_disk_usage=disk_usage,
            max_size=mcp.max_submission_size,
        )

    @property
    def directory(self: Self) -> Path:
        '''The cache directory.'''
        return self.__directory

    @property
    def max_entries(self: Self) -> int:
        '''The largest number of files kept.'''
        return self.__max_entries

    @property
    def max_disk_usage(self: Self) -> int:
        '''The largest total size of the files kept, in bytes.'''
        return self.__max_disk_usage

    @property
    def max_size(self: Self) -> int | None:
        '''The largest size of a submitted file, in bytes, or None for no limit.'''
        return self.__max_size

    def stat(self: Self) -> tuple[int, int]:
        '''Return the number of files stored and their total size in bytes.'''
        if not self.__directory.is_dir():
            return 0, 0

        with self.__locked():
            sizes = self.__entries()

        return len(sizes), sum(size for _, _, size in sizes)

    def prune(self: Self) -> tuple[int, int]:
        '''Delete unused files beyond the limits and leftovers of failed writes, returning the files deleted and bytes freed.'''
        if not self.__directory.is_dir():
            return 0, 0

        with self.__locked():
            return self.__trim()

    def __entries(self: Self) -> list[tuple[int, Path, int]]:
        '''Return the modification time, path, and size of each stored file. The lock of the cache MUST be held.'''
        entries: list[tuple[int, Path, int]] = []

        with os.scandir(self.__directory) as it:
            for child in it:
                if child.is_dir(follow_symlinks=False) and _ENTRY_RE.fullmatch(child.name):
                    with contextlib.suppress(OSError):
                        entries.append((child.stat(follow_symlinks=False).st_mtime_ns, Path(child.path), _dir_size(Path(child.path))))

        return entries

    @contextlib.contextmanager
    def __locked(self: Self) -> Generator[None, None, None]:
        '''Hold the lock of the cache, creating the cache directory first if needed.'''
        self.__directory.mkdir(parents=True, exist_ok=True)

        with FileLock(self.__directory / LOCK_FILE):
            yield

    @contextlib.contextmanager
    def file(self: Self, data: str, filename: str) -> Generator[Path, None, None]:
        '''Provide the path of a stored file holding the Base64 `data`, named after `filename`.

           The data is identified without decoding it, and is decoded in
           chunks while storing it if it is not already stored. The file is
           kept at least until the `with` block ends.

           Raises ToolError if the data is not valid Base64, or decodes to
           more than `max_size` bytes.'''
        name = safe_filename(filename)

        with self.__entry({name: data}) as entry:
            yield entry / name

    @contextlib.contextmanager
    def files(self: Self, primary: str, files: Mapping[str, str]) -> Generator[Path, None, None]:
        '''Provide the path of the stored file named `primary` of a set mapping filenames to Base64 data.

           The files are stored together in one directory under their
           names, so that files of the set that refer to each other by name,
           such as a CUE sheet and its track files, can be found. Each name
           MUST be a plain filename, and `primary` MUST be one of them. The
           set is identified, stored and kept as file() does for one file,
           and a set of one file is the same entry as that file.

           Raises ToolError if a name is invalid, `primary` is not in the
           set, data is not valid Base64, or a file decodes to more than
           `max_size` bytes.'''
        if not files:
            raise ToolError('A submitted set of files must not be empty')

        for name in files:
            set_filename(name)

        if primary not in files:
            raise ToolError(f'{primary!r} must be one of the submitted files')

        with self.__entry(files) as entry:
            yield entry / primary

    @contextlib.contextmanager
    def __entry(self: Self, files: Mapping[str, str]) -> Generator[Path, None, None]:
        '''Provide the stored directory holding files mapping sanitized names to Base64 data.'''
        for name, data in files.items():
            size = decoded_size(data)

            if self.__max_size is not None and size > self.__max_size:
                raise ToolError(f'{name} is {size} bytes, more than the limit of {self.__max_size} bytes for submitted files')

        if len(files) == 1:
            ((name, data),) = files.items()
            key = text_digest(data) + b'/' + name.encode('utf-8')
        else:
            # NUL cannot occur in a filename, and the digests have a fixed length, so this encoding is unambiguous.
            key = b'set\0' + b''.join(
                name.encode('utf-8') + b'\0' + text_digest(data) for name, data in sorted(files.items())
            )

        entry = self.__directory / hashlib.sha256(key).hexdigest()
        reader = self.__open(entry, files.keys())

        if reader is None:
            reader = self.__store(entry, files)

        try:
            yield entry
        finally:
            with self.__locked():
                reader.release()

                # The end of a call counts as a use as well, so that files used by long calls are not the first to go.
                with contextlib.suppress(OSError):
                    os.utime(entry)

                self.__trim()

    def __open(self: Self, entry: Path, names: Iterable[str]) -> FileLock | None:
        '''Return a shared lock on a stored file, marking it as used, or None if it is not stored.'''
        with self.__locked():
            if not _stored_file(entry, *names):
                return None

            return self.__use(entry)

    @staticmethod
    def __use(entry: Path) -> FileLock:
        '''Take a shared lock on a stored file and mark it as used. The lock of the cache MUST be held.'''
        reader = FileLock(_lock_path(entry), shared=True)
        reader.acquire()

        try:
            os.utime(entry)
        except BaseException:
            reader.release()
            raise

        return reader

    def __store(self: Self, entry: Path, files: Mapping[str, str]) -> FileLock:
        '''Decode and store a file, returning a shared lock on it.

           If another caller stored the same file in the meantime, that one
           is used instead.'''
        with self.__locked():
            temp = self.__directory / f'{TEMP_PREFIX}{uuid.uuid4().hex}'
            writer = FileLock(_lock_path(temp))
            writer.acquire()

            try:
                temp.mkdir()
            except BaseException:
                writer.release()
                _lock_path(temp).unlink(missing_ok=True)
                raise

        try:
            for name, data in files.items():
                with (temp / name).open('xb') as output:
                    for chunk in decode_chunks(data):
                        output.write(chunk)

            with self.__locked():
                if not _stored_file(entry, *files):
                    # A damaged entry is replaced, unless it is in use, in which case the rename below fails.
                    if os.path.lexists(entry):
                        _delete_dir(entry)

                    reader = FileLock(_lock_path(entry), shared=True)
                    reader.acquire()

                    try:
                        replace_file(temp, entry)
                    except BaseException:
                        reader.release()
                        raise
                else:
                    reader = self.__use(entry)

                try:
                    self.__trim()
                except BaseException:
                    reader.release()
                    raise

            return reader
        finally:
            shutil.rmtree(temp, ignore_errors=True)
            writer.release()

            with contextlib.suppress(OSError):
                _lock_path(temp).unlink(missing_ok=True)

    def __trim(self: Self) -> tuple[int, int]:
        '''Delete unused files until the limits are met, and leftovers of failed writes. The lock of the cache MUST be held.

           Returns the number of stored files deleted and the bytes they held.

           Only subdirectories and lock files with the names this cache
           gives them are deleted, so that a damaged or shared directory
           cannot make this delete anything else.'''
        entries: list[tuple[int, Path, int]] = []
        lock_files: list[str] = []

        with os.scandir(self.__directory) as it:
            for child in it:
                if child.name.endswith(DIR_LOCK_SUFFIX):
                    lock_files.append(child.name)
                    continue

                if not child.is_dir(follow_symlinks=False):
                    continue

                if _ENTRY_RE.fullmatch(child.name):
                    with contextlib.suppress(OSError):
                        entries.append((child.stat(follow_symlinks=False).st_mtime_ns, Path(child.path), _dir_size(Path(child.path))))
                elif _TEMP_RE.fullmatch(child.name):
                    # The writer holds the lock until it is done, so this only deletes the leftovers of writers that are gone.
                    _delete_dir(Path(child.path))

        # Lock files left behind without their subdirectory, which only happens when deleting them failed.
        for lock_name in lock_files:
            stem = lock_name.removesuffix(DIR_LOCK_SUFFIX)

            if (_ENTRY_RE.fullmatch(stem) or _TEMP_RE.fullmatch(stem)) and not os.path.lexists(self.__directory / stem):
                lock = FileLock(self.__directory / lock_name)

                if lock.acquire(blocking=False):
                    lock.release()

                    with contextlib.suppress(OSError):
                        (self.__directory / lock_name).unlink(missing_ok=True)

        count = len(entries)
        total = sum(size for _, _, size in entries)
        removed = freed = 0

        for _, directory, size in sorted(entries, key=lambda x: (x[0], x[1].name)):
            if count <= self.__max_entries and total <= self.__max_disk_usage:
                break

            if _delete_dir(directory):
                count -= 1
                total -= size
                removed += 1
                freed += size

        return removed, freed


__all__: Final = (
    'DECODE_CHUNK_SIZE',
    'DIR_LOCK_SUFFIX',
    'LOCK_FILE',
    'TEMP_PREFIX',
    'SubmissionStore',
    'decode_chunks',
    'decoded_size',
    'safe_filename',
    'set_filename',
    'text_digest',
)
