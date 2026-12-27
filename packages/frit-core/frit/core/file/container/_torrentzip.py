# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Writer for deterministic TorrentZip and RVZSTD ZIP archives.

   Both formats are defined so that the same set of files always produces
   a byte-identical archive. This implementation follows the TorrentZip
   specification as documented by Igir (https://igir.io/misc/torrentzip/),
   which also covers RVZSTD, and the RVZSTD specification of RomVault
   (https://wiki.romvault.com/doku.php?id=rvzstd):

   - Members are sorted by their lowercase names, comparing UTF-16 code
     units, with `\\` replaced by `/`. Names that differ only in case are
     further ordered by their original names, so that the order never
     depends on the order in which members were added.
   - Names are encoded in code page 437 when possible, and in UTF-8 with
     general purpose bit 11 set otherwise. Code page 437 is used with the
     mapping of Python’s cp437 codec, which matches that of .NET, used by
     RomVault, in mapping bytes below 0x20 to control characters.
   - Directory entries are only kept for directories that no other member
     implies. They are stored as empty members.
   - All timestamps, attributes, and other metadata are fixed, and Zip64
     records are only used where the sizes or offsets require them.
   - TorrentZip members are compressed as raw deflate streams by zlib
     1.1.3 at level 9, which the specification requires.
   - RVZSTD members are compressed by zstd 1.5.5 at level 19 in its
     multithreaded mode, flushing the input before ending each frame,
     except that empty members are stored.
   - The archive comment holds the CRC-32 of the central directory.

   Other releases of zlib and zstd do not necessarily produce the same
   output, so both formats are only supported when the optional
   frit.native.zip package, which links the required releases, is
   installed. available() reports whether it is, and creating a writer
   without it raises RuntimeError before the target file is created.'''

import logging
import struct

from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Final, Protocol, Self
lazy import os
lazy import zlib

lazy from concurrent.futures import ThreadPoolExecutor
lazy from itertools import batched
lazy from threading import Lock

lazy from ..exceptions import ContainerError
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...threads import get_max_threads, reserve_threads

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from pathlib import Path

    from ..node import MemberOpener
    from ...types.file import ROBinary, WRBinary

_LOGGER: Final = logging.getLogger(__name__)

# The values that mark fields as stored in Zip64 records, which are also the limits at or above which values are stored there.
_MASK_16: Final = 0xFFFF
_MASK_32: Final = 0xFFFF_FFFF
_LIMIT_16: Final = _MASK_16
_LIMIT_32: Final = _MASK_32

_LOCAL_HEADER: Final = struct.Struct('<IHHHHHIIIHH')
_CENTRAL_HEADER: Final = struct.Struct('<IHHHHHHIIIHHHHHII')
_ZIP64_END: Final = struct.Struct('<IQHHIIQQQQ')
_ZIP64_LOCATOR: Final = struct.Struct('<IIQI')
_END: Final = struct.Struct('<IHHHHIIH')

_LOCAL_SIGNATURE: Final = 0x0403_4B50
_CENTRAL_SIGNATURE: Final = 0x0201_4B50
_ZIP64_END_SIGNATURE: Final = 0x0606_4B50
_ZIP64_LOCATOR_SIGNATURE: Final = 0x0706_4B50
_END_SIGNATURE: Final = 0x0605_4B50
_ZIP64_EXTRA_ID: Final = 0x0001

_FLAG_MAX_COMPRESSION: Final = 0x0002
_FLAG_UTF8: Final = 0x0800
_METHOD_STORE: Final = 0
_METHOD_DEFLATE: Final = 8
_METHOD_ZSTD: Final = 93
_VERSION_DEFAULT: Final = 20
_VERSION_ZIP64: Final = 45
_VERSION_ZSTD: Final = 63

_DEFLATE_LEVEL: Final = 9
_ZSTD_LEVEL: Final = 19
# The output of zstd in its multithreaded mode does not depend on the number of workers, which only bounds the memory and processor time used.
_ZSTD_MAX_WORKERS: Final = 4
_DEFLATE_MAX_THREADS: Final = 8
_DEFLATE_MIN_PARALLEL_SIZE: Final = 0x4000
_CHUNK_SIZE: Final = 0x10_0000


class Compressor(Protocol):
    '''A streaming compressor for the data of one archive member.'''

    def compress(self: Self, data: bytes, /) -> bytes:
        '''Compress data, returning whatever output is ready.'''

    def finish(self: Self) -> bytes:
        '''Complete the compressed stream, returning the remaining output.'''

    def close(self: Self) -> None:
        '''Release the resources of the compressor.'''


@cache
def _native() -> tuple[Callable[[], Compressor], Callable[[int], Compressor]] | None:
    '''Return factories for the compressors of frit.native.zip, or None if it is not installed.'''
    try:
        from frit.native.zip import DeflateCompressor, ZstdCompressor
    except ImportError as exc:
        _LOGGER.debug('Native ZIP compressors unavailable: %s', exc)
        return None

    return lambda: DeflateCompressor(_DEFLATE_LEVEL), lambda workers: ZstdCompressor(_ZSTD_LEVEL, workers=workers)


def available() -> bool:
    '''Return whether TorrentZip and RVZSTD archives can be written, which requires frit.native.zip.'''
    return _native() is not None


def _require_native() -> tuple[Callable[[], Compressor], Callable[[int], Compressor]]:
    native = _native()

    if native is None:
        raise RuntimeError('Writing TorrentZip and RVZSTD archives requires the frit-native-zip package; install frit-core[zip]')

    return native


@contextmanager
def _container_errors() -> Iterator[None]:
    '''Raise the errors reported by the compressors of frit.native.zip as ContainerError.'''
    from frit.native.zip import CompressionError

    try:
        yield
    except CompressionError as exc:
        raise ContainerError(str(exc)) from exc


class _ZstdCompressor:
    '''A zstd compressor whose workers are reserved with frit.core.threads.reserve_threads() until it is closed.

       The calling thread mostly waits for the workers of the multithreaded
       mode of zstd, so it is counted as one of them, and the others are
       reserved. At least one worker is always used, even when none can be
       reserved, as the output of the multithreaded mode, which RVZSTD
       archives are written with, differs from that of the single threaded
       one.'''
    __slots__ = ('__compressor', '__reservation', '__workers')

    def __init__(self: Self, factory: Callable[[int], Compressor]) -> None:
        self.__reservation = reserve_threads(min(get_max_threads(), _ZSTD_MAX_WORKERS) - 1)

        self.__workers = self.__reservation.count + 1

        try:
            self.__compressor = factory(self.__workers)
        except BaseException:
            self.__reservation.release()
            raise

    @property
    def workers(self: Self) -> int:
        '''The number of workers zstd compresses with.'''
        return self.__workers

    def compress(self: Self, data: bytes, /) -> bytes:
        return self.__compressor.compress(data)

    def finish(self: Self) -> bytes:
        return self.__compressor.finish()

    def close(self: Self) -> None:
        try:
            self.__compressor.close()
        finally:
            self.__reservation.release()


def deflate_compressor() -> Callable[[], Compressor]:
    '''Return a factory for compressors producing TorrentZip deflate streams.

       Raises RuntimeError if frit.native.zip is not installed.'''
    return _require_native()[0]


def zstd_compressor() -> Callable[[], Compressor]:
    '''Return a factory for compressors producing RVZSTD zstd frames.

       Raises RuntimeError if frit.native.zip is not installed.'''
    factory = _require_native()[1]
    return lambda: _ZstdCompressor(factory)


@dataclass(frozen=True, slots=True, kw_only=True)
class Variant:
    '''The parameters that distinguish TorrentZip from RVZSTD archives.'''
    name: str
    comment_prefix: bytes
    time: int
    date: int
    compressor: Callable[[], Callable[[], Compressor]]
    zstd: bool


TORRENTZIP: Final = Variant(
    name='TorrentZip',
    comment_prefix=b'TORRENTZIPPED-',
    time=0xBC00,  # 23:32:00
    date=0x2198,  # 1996-12-24
    compressor=deflate_compressor,
    zstd=False,
)
RVZSTD: Final = Variant(
    name='RVZSTD',
    comment_prefix=b'RVZSTD-',
    time=0,
    date=0,
    compressor=zstd_compressor,
    zstd=True,
)


def has_torrentzip_comment(stream: ROBinary, /, *, variant: Variant = TORRENTZIP) -> bool:
    '''Check the deterministic ZIP end record and central directory CRC without inflating any members.

       This is a heuristic for identifying an existing TorrentZip. The
       comment does not cover the compressed payloads. The stream position
       after this check is unspecified.'''
    prefix = variant.comment_prefix
    comment_size = len(prefix) + 8
    end_offset = stream.seek(0, os.SEEK_END) - _END.size - comment_size
    if end_offset < 0:
        return False

    stream.seek(end_offset)
    footer = stream.read(_END.size + comment_size)
    if len(footer) != _END.size + comment_size:
        return False

    signature, disk, central_disk, disk_count, count, size, start, length = _END.unpack_from(footer)
    comment = footer[_END.size:]
    if (
        signature != _END_SIGNATURE or disk or central_disk or disk_count != count or length != comment_size
        or not comment.startswith(prefix) or any(byte not in b'0123456789ABCDEF' for byte in comment[len(prefix):])
    ):
        return False

    if count == _MASK_16 or size == _MASK_32 or start == _MASK_32:
        directory = _zip64_directory(stream, end_offset)
        if directory is None:
            return False
        start, size, end_offset = directory

    if start + size != end_offset:
        return False

    stream.seek(start)
    crc = 0
    while size:
        chunk = stream.read(min(size, _CHUNK_SIZE))
        if not chunk:
            return False
        crc = zlib.crc32(chunk, crc)
        size -= len(chunk)
    return crc == int(comment[len(prefix):], 16)


def _zip64_directory(stream: ROBinary, end_offset: int) -> tuple[int, int, int] | None:
    '''Read the central directory offset, size, and end from a single-disk ZIP64 footer.'''
    locator_offset = end_offset - _ZIP64_LOCATOR.size
    if locator_offset < _ZIP64_END.size:
        return None

    stream.seek(locator_offset)
    locator = stream.read(_ZIP64_LOCATOR.size)
    if len(locator) != _ZIP64_LOCATOR.size:
        return None
    signature, disk, record_offset, disks = _ZIP64_LOCATOR.unpack(locator)
    if signature != _ZIP64_LOCATOR_SIGNATURE or disk or disks != 1 or record_offset + _ZIP64_END.size > locator_offset:
        return None

    stream.seek(record_offset)
    record = stream.read(_ZIP64_END.size)
    if len(record) != _ZIP64_END.size:
        return None
    signature, length, _, _, disk, central_disk, disk_count, count, size, start = _ZIP64_END.unpack(record)
    if (
        signature != _ZIP64_END_SIGNATURE or disk or central_disk or disk_count != count
        or record_offset + 12 + length != locator_offset or length < _ZIP64_END.size - 12
    ):
        return None

    return start, size, record_offset


@dataclass(frozen=True, slots=True, kw_only=True)
class _Entry:
    '''A member whose compressed data has been stored in the spool file.'''
    name: str
    encoded: bytes
    utf8: bool
    crc: int
    size: int
    compressed_size: int
    spans: tuple[tuple[int, int], ...]


def _mask_32(value: int) -> int:
    '''Return the value to store in a 32-bit field whose value is stored in a Zip64 record if it reaches the limit.'''
    return _MASK_32 if value >= _LIMIT_32 else value


def _sort_key(entry: _Entry) -> tuple[bytes, bytes]:
    '''Order members by lowercase name, comparing UTF-16 code units, and then by name.'''
    return entry.name.lower().encode('utf-16-be'), entry.name.encode('utf-16-be')


def _encode_name(name: str) -> tuple[bytes, bool]:
    '''Encode a member name, returning the encoded name and whether it is UTF-8.'''
    try:
        return name.encode('cp437'), False
    except UnicodeEncodeError:
        return name.encode('utf-8'), True


def _implied_directories(names: set[str]) -> set[str]:
    '''Return the directories that are implied by the given member names.'''
    ret = set()

    for name in names:
        index = name.find('/')

        while 0 <= index < len(name) - 1:
            ret.add(name[:index + 1])
            index = name.find('/', index + 1)

    return ret


class TorrentZipWriter:
    '''Writes a TorrentZip or RVZSTD archive to a new file.

       The target file is created exclusively when the writer is created,
       after confirming that a suitable compressor is available. Members
       are compressed as they are added and kept in a spool file, as their
       order in the archive depends on all of their names. The archive is
       written out by close().

       If adding a member fails, the writer is marked as failed, and close()
       only closes the target file, which the caller is expected to remove.

       Callers MUST NOT use the same writer concurrently. add_files()
       coordinates its own compression threads and serializes spool writes.'''
    __slots__ = (
        '__closed',
        '__compressor',
        '__entries',
        '__failed',
        '__file',
        '__spool',
        '__spool_lock',
        '__variant',
    )

    def __init__(self: Self, path: Path, variant: Variant) -> None:
        self.__variant = variant
        self.__compressor = variant.compressor()
        self.__entries: dict[str, _Entry] = {}
        self.__closed = False
        self.__failed = False
        self.__file = path.open('xb')
        self.__spool = SpooledCompressedTempFile()
        self.__spool_lock = Lock()

    def add(self: Self, name: str, source: ROBinary) -> None:
        '''Compress the data of a member from a binary stream into the spool file.

           Raises ValueError for empty or duplicate names and for directory
           members with contents.'''
        self.__check_open()
        try:
            name = self.__check_name(name)
            self.__entries[name] = self.__compress(name, source)
        except BaseException:
            self.__failed = True
            raise

    def add_files(
        self: Self,
        members: Iterable[tuple[str, MemberOpener]],
        *,
        progress: Callable[[int], None] | None = None,
    ) -> None:
        '''Add members from independent streams opened and closed by the writer.

           TorrentZip can compress several members at once, using at most
           eight threads including the caller. Openers may run concurrently.
           Progress is reported on the calling thread.'''
        self.__check_open()
        try:
            if self.__variant.zstd:
                self.__add_serial(members, progress)
                return

            with reserve_threads(_DEFLATE_MAX_THREADS - 1) as reservation:
                if reservation.count:
                    self.__add_parallel(members, reservation.count, progress)
                else:
                    self.__add_serial(members, progress)
        except BaseException:
            self.__failed = True
            raise

    def __check_open(self: Self) -> None:
        if self.__closed:
            raise ValueError('Cannot add members to a closed archive')

    def __check_name(self: Self, name: str) -> str:
        name = name.replace('\\', '/')
        if not name.strip('/'):
            raise ValueError(f'Invalid archive member name {name!r}')
        if name in self.__entries:
            raise ValueError(f'Duplicate archive member {name!r}')
        return name

    def __add_serial(
        self: Self,
        members: Iterable[tuple[str, MemberOpener]],
        progress: Callable[[int], None] | None,
    ) -> int:
        size = 0
        for name, opener in members:
            name = self.__check_name(name)
            entry = self.__compress_file(name, opener, progress)
            self.__entries[name] = entry
            size += entry.size
        return size

    def __add_parallel(
        self: Self,
        members: Iterable[tuple[str, MemberOpener]],
        workers: int,
        progress: Callable[[int], None] | None,
    ) -> None:
        parallel = True
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for batch in batched(members, workers + 1):
                # Scheduling can dominate compression for tiny members. Use the previous batch to choose how to run this one.
                minimum_size = len(batch) * _DEFLATE_MIN_PARALLEL_SIZE
                if not parallel:
                    parallel = self.__add_serial(batch, progress) >= minimum_size
                    continue

                jobs: dict[str, MemberOpener] = {}
                for name, opener in batch:
                    name = self.__check_name(name)
                    if name in jobs:
                        raise ValueError(f'Duplicate archive member {name!r}')
                    jobs[name] = opener

                pending = iter(jobs.items())
                first, opener = next(pending)
                futures = tuple(pool.submit(self.__compress_file, name, open_member) for name, open_member in pending)
                entry = self.__compress_file(first, opener, progress)
                self.__entries[first] = entry
                size = entry.size
                for future in futures:
                    entry = future.result()
                    self.__entries[entry.name] = entry
                    size += entry.size
                    if progress is not None and entry.size:
                        progress(entry.size)
                parallel = size >= minimum_size

    def __compress_file(
        self: Self, name: str, opener: MemberOpener, progress: Callable[[int], None] | None = None,
    ) -> _Entry:
        with opener() as source:
            return self.__compress(name, source, progress)

    @_container_errors()
    def __compress(self: Self, name: str, source: ROBinary, progress: Callable[[int], None] | None = None) -> _Entry:
        directory = name.endswith('/')
        crc = 0
        size = 0
        spans: list[tuple[int, int]] = []
        # Empty RVZSTD members are stored, so their compressor is only created once there is data.
        compressor = None if self.__variant.zstd else self.__compressor()

        try:
            while chunk := source.read(_CHUNK_SIZE):
                if progress is not None:
                    progress(len(chunk))
                if directory:
                    raise ValueError(f'Directory member {name!r} has contents')

                chunk = bytes(chunk)
                crc = zlib.crc32(chunk, crc)
                size += len(chunk)

                if compressor is None:
                    compressor = self.__compressor()

                self.__append(compressor.compress(chunk), spans)

            if compressor is not None:
                self.__append(compressor.finish(), spans)
        finally:
            if compressor is not None:
                compressor.close()

        encoded, utf8 = _encode_name(name)
        return _Entry(
            name=name,
            encoded=encoded,
            utf8=utf8,
            crc=crc,
            size=size,
            compressed_size=sum(length for _, length in spans),
            spans=tuple(spans),
        )

    def __append(self: Self, data: bytes, spans: list[tuple[int, int]]) -> None:
        if not data:
            return

        # Compression runs independently. Only the append and its offset must be serialized.
        with self.__spool_lock:
            offset = self.__spool.tell()
            self.__spool.write(data)

        if spans:
            start, previous_length = spans[-1]
            if start + previous_length == offset:
                spans[-1] = (start, previous_length + len(data))
                return
        spans.append((offset, len(data)))

    def close(self: Self) -> None:
        '''Write out the archive, unless adding a member failed, and close the target file.'''
        if self.__closed:
            return

        self.__closed = True

        try:
            if not self.__failed:
                self.__write()
        finally:
            try:
                self.__spool.close()
            finally:
                self.__file.close()

    def __write(self: Self) -> None:
        implied = _implied_directories(set(self.__entries))
        entries = sorted(
            filter(lambda x: x.name not in implied, self.__entries.values()),
            key=_sort_key,
        )
        central = bytearray()
        position = 0

        for entry in entries:
            local = self.__local_header(entry, position)
            self.__file.write(local)
            self.__copy_data(entry, self.__file)
            central += self.__central_header(entry, position)
            position += len(local) + entry.compressed_size

        self.__file.write(central)
        self.__file.write(self.__end(central, position, len(entries)))

    def __copy_data(self: Self, entry: _Entry, target: WRBinary) -> None:
        for offset, remaining in entry.spans:
            self.__spool.seek(offset)

            while remaining:
                chunk = self.__spool.read(min(remaining, _CHUNK_SIZE))

                if not chunk:
                    raise OSError('Spooled archive member data is truncated')

                target.write(chunk)
                remaining -= len(chunk)

    def __version_method(self: Self, entry: _Entry) -> tuple[int, int]:
        '''Return the version needed to extract a member, without regard for Zip64, and its compression method.'''
        if not self.__variant.zstd:
            return _VERSION_DEFAULT, _METHOD_DEFLATE

        if not entry.size:
            return _VERSION_DEFAULT, _METHOD_STORE

        return _VERSION_ZSTD, _METHOD_ZSTD

    def __flags(self: Self, entry: _Entry) -> int:
        return _FLAG_MAX_COMPRESSION | (_FLAG_UTF8 if entry.utf8 else 0)

    def __local_header(self: Self, entry: _Entry, position: int) -> bytes:
        version, method = self.__version_method(entry)
        extra = b''

        # The local header only has a Zip64 record when the uncompressed size requires one.
        if entry.size >= _LIMIT_32:
            version = max(version, _VERSION_ZIP64)
            fields = [entry.size, entry.compressed_size] + ([position] if position >= _LIMIT_32 else [])
            extra = struct.pack(f'<HH{len(fields)}Q', _ZIP64_EXTRA_ID, 8 * len(fields), *fields)

        if entry.size >= _LIMIT_32 or entry.compressed_size >= _LIMIT_32:
            sizes = (_MASK_32, _MASK_32)
        else:
            sizes = (entry.compressed_size, entry.size)

        return _LOCAL_HEADER.pack(
            _LOCAL_SIGNATURE,
            version,
            self.__flags(entry),
            method,
            self.__variant.time,
            self.__variant.date,
            entry.crc,
            *sizes,
            len(entry.encoded),
            len(extra),
        ) + entry.encoded + extra

    def __central_header(self: Self, entry: _Entry, position: int) -> bytes:
        version, method = self.__version_method(entry)
        fields = [x for x in (entry.size, entry.compressed_size, position) if x >= _LIMIT_32]
        extra = b''

        # Unlike the local header, each value that requires it has its own field in the Zip64 record.
        if fields:
            version = max(version, _VERSION_ZIP64)
            extra = struct.pack(f'<HH{len(fields)}Q', _ZIP64_EXTRA_ID, 8 * len(fields), *fields)

        return _CENTRAL_HEADER.pack(
            _CENTRAL_SIGNATURE,
            0,
            version,
            self.__flags(entry),
            method,
            self.__variant.time,
            self.__variant.date,
            entry.crc,
            _mask_32(entry.compressed_size),
            _mask_32(entry.size),
            len(entry.encoded),
            len(extra),
            0,
            0,
            0,
            0,
            _mask_32(position),
        ) + entry.encoded + extra

    def __end(self: Self, central: bytes | bytearray, start: int, count: int) -> bytes:
        ret = b''
        comment = self.__variant.comment_prefix + f'{zlib.crc32(central):08X}'.encode('ascii')

        if len(central) >= _LIMIT_32 or start >= _LIMIT_32 or count >= _LIMIT_16:
            ret += _ZIP64_END.pack(
                _ZIP64_END_SIGNATURE,
                _ZIP64_END.size - 12,
                _VERSION_ZIP64,
                _VERSION_ZIP64,
                0,
                0,
                count,
                count,
                len(central),
                start,
            )
            ret += _ZIP64_LOCATOR.pack(_ZIP64_LOCATOR_SIGNATURE, 0, start + len(central), 1)

        return ret + _END.pack(
            _END_SIGNATURE,
            0,
            0,
            _MASK_16 if count >= _LIMIT_16 else count,
            _MASK_16 if count >= _LIMIT_16 else count,
            _mask_32(len(central)),
            _mask_32(start),
            len(comment),
        ) + comment
