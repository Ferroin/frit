# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Limits on expanded input data.'''

from threading import Lock
from typing import TYPE_CHECKING
lazy from zipfile import ZIP_STORED

from ..types.exceptions import FRITException
from ..types.file import ROFileBase

if TYPE_CHECKING:
    from collections.abc import Callable
    from io import BufferedReader
    from pathlib import Path
    from typing import Final, Self
    from zipfile import ZipFile, ZipInfo

    from ..types.file import ROBinaryFile, WRBinary

DEFAULT_MAX_EXPANDED_SIZE: Final = 16 << 30
_READ_CHUNK: Final = 1 << 20
_lock: Final = Lock()
_max_expanded_size: int | None = DEFAULT_MAX_EXPANDED_SIZE


class ExpansionLimitError(FRITException):
    '''Compressed input exceeds the configured expanded size limit.'''


def set_max_expanded_size(size: int | None) -> None:
    '''Set the process-wide expanded size limit in bytes, or disable it with None.'''
    if size is not None and size < 0:
        raise ValueError('Expanded size limit must be nonnegative')
    global _max_expanded_size
    with _lock:
        _max_expanded_size = size


def get_max_expanded_size() -> int | None:
    '''Return the process-wide expanded size limit in bytes.'''
    with _lock:
        return _max_expanded_size


def check_expanded_size(size: int) -> None:
    '''Reject a decoded size greater than the configured limit.'''
    _check(size, get_max_expanded_size())


def _check(size: int, limit: int | None) -> None:
    if limit is not None and size > limit:
        raise ExpansionLimitError(f'Expanded data exceeds the configured limit of {limit} bytes')


class LimitedExpansionReader(ROFileBase):
    '''Bound reads from a decoder by decoded position. Instances require exclusive use.'''

    __slots__ = ('_source', '_limit', '_owned')

    def __init__(self: Self, source: ROBinaryFile, owned: BufferedReader | None = None) -> None:
        '''`owned`, if given, is the file the decoder reads, which is closed after the decoder.'''
        self._source = source
        self._limit = get_max_expanded_size()
        self._owned = owned

    def read(self: Self, size: int = -1) -> bytes:
        if self._limit is None or size == 0:
            return self._source.read(size)
        position = self._source.tell()
        _check(position, self._limit)
        probe = self._limit - position + 1
        count = probe if size < 0 else min(size, probe)
        if count <= _READ_CHUNK:
            data = self._source.read(count)
            _check(position + len(data), self._limit)
            return data

        chunks: list[bytes] = []
        while count:
            chunk = self._source.read(min(count, _READ_CHUNK))
            if not chunk:
                break
            position += len(chunk)
            _check(position, self._limit)
            chunks.append(chunk)
            count -= len(chunk)
        return b''.join(chunks)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        if self._limit is None:
            return self._source.seek(offset, whence)
        if whence not in (0, 1, 2):
            raise ValueError(f'Invalid whence: {whence}')
        if whence == 2:
            while self.read(_READ_CHUNK):
                pass
        position = offset if whence == 0 else self.tell() + offset
        _check(position, self._limit)
        return self._source.seek(position)

    def seekable(self: Self) -> bool:
        return True

    def tell(self: Self) -> int:
        return self._source.tell()

    def close(self: Self) -> None:
        try:
            self._source.close()
        finally:
            if self._owned is not None:
                self._owned.close()

    @property
    def closed(self: Self) -> bool:
        return self._source.closed

    @property
    def name(self: Self) -> str | Path:
        return self._source.name


def open_shared_decoder(path: Path, decoder: Callable[[BufferedReader], ROBinaryFile], /) -> LimitedExpansionReader:
    '''Open `path` with open_shared(), and return a bounded reader of the data `decoder` decodes from it.

       Unlike the decoders' own open() functions, this lets the file be
       renamed, replaced, or deleted while it is open on Windows. The file
       is closed with the reader, or if `decoder` fails.'''
    from ..util import open_shared

    file = open_shared(path)
    try:
        return LimitedExpansionReader(decoder(file), file)
    except BaseException:
        file.close()
        raise


class LimitedExpansionWriter:
    '''Bound decoder output to a sink. Instances require exclusive use.'''

    __slots__ = ('_target', '_limit', '_size')

    def __init__(self: Self, target: WRBinary) -> None:
        self._target = target
        self._limit = get_max_expanded_size()
        self._size = 0

    def write(self: Self, data: bytes) -> int:
        _check(self._size + len(data), self._limit)
        written = self._target.write(data)
        self._size += written
        return written


def open_zip_entry(archive: ZipFile, entry: ZipInfo) -> ROBinaryFile:
    '''Open an entry from a ZIP archive or ZIP-based ROM with an expansion limit.'''
    if entry.compress_type == ZIP_STORED:
        return archive.open(entry, mode='r')
    check_expanded_size(entry.file_size)
    return LimitedExpansionReader(archive.open(entry, mode='r'))
