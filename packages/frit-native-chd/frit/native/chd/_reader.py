# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Python stream and lifetime management for the Rust CHD decoder.'''

from contextlib import contextmanager
from threading import Lock, RLock
from typing import TYPE_CHECKING, Final, final
from weakref import ReferenceType, ref
lazy import os

lazy from concurrent.futures import ThreadPoolExecutor
lazy from contextlib import ExitStack
lazy from functools import partial
lazy from operator import index as as_index

lazy from ._chd import Image

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from types import TracebackType
    from typing import Self

    from ._chd import Decoder, Source

_STREAM_LOCKS: Final[dict[int, tuple[ReferenceType[object], RLock]]] = {}
_STREAM_LOCKS_LOCK: Final = RLock()
_SHARED_STREAM_LOCK: Final = RLock()


def _forget_stream(key: int, source_ref: ReferenceType[object]) -> None:
    with _STREAM_LOCKS_LOCK:
        entry = _STREAM_LOCKS.get(key)
        if entry is not None and entry[0] is source_ref:
            del _STREAM_LOCKS[key]


def _stream_lock(source: object) -> RLock:
    key = id(source)
    with _STREAM_LOCKS_LOCK:
        entry = _STREAM_LOCKS.get(key)
        if entry is not None and entry[0]() is source:
            return entry[1]
        try:
            source_ref = ref(source, partial(_forget_stream, key))
        except TypeError:
            return _SHARED_STREAM_LOCK
        lock = RLock()
        _STREAM_LOCKS[key] = source_ref, lock
        return lock


class _Stream:
    __slots__ = ('_source', '_lock', '__weakref__')

    def __init__(self: Self, source: Source, lock: RLock | None) -> None:
        self._source = source
        self._lock = _stream_lock(source) if lock is None else lock

    def size(self: Self) -> int:
        with self._lock:
            return self._source.seek(0, 2)

    def read_at(self: Self, offset: int, size: int) -> bytes:
        with self._lock:
            self._source.seek(offset)
            data = self._source.read(size)
        if not isinstance(data, bytes):
            raise TypeError(f'CHD source returned {type(data).__name__} instead of bytes')
        if len(data) > size:
            raise ValueError('CHD source returned more data than requested')
        return data


@final
class ChdReader:
    '''Read CHD hunks from a path or seekable stream, optionally with a parent.

       The caller retains ownership of supplied streams and parent readers. Keep
       them open while the reader is in use. Readers sharing the same Python
       stream serialize seek and read operations on that stream. An individual
       reader rejects reentrant or concurrent operations. Supply `source_lock`
       when other consumers use their own lock to serialize access to the
       source stream. All readers of that stream must use the same lock.
    '''
    __slots__ = ('_image', '_decoder', '_parent', '_busy', '_geometry', '_stream')

    def __init__(
        self: Self, source: str | bytes | os.PathLike[str] | os.PathLike[bytes] | Source, /, *,
        parent: ChdReader | None = None, source_lock: RLock | None = None,
    ) -> None:
        self._busy = Lock()
        self._parent = parent
        if isinstance(source, (str, bytes, os.PathLike)):
            path, stream = os.fsdecode(source), None
        else:
            path, stream = None, _Stream(source, source_lock)
        if parent is not None and not isinstance(parent, ChdReader):
            raise TypeError('CHD parent must be a ChdReader')
        with ExitStack() as stack:
            parent_image = None if parent is None else stack.enter_context(parent._lease(parent=True))[0]
            image = Image(path, None if stream is None else ref(stream), parent_image)
        self._stream = stream
        self._image: Image | None = image
        self._decoder: Decoder | None = image.decoder()
        self._geometry = (image.version, image.hunk_bytes, image.hunk_count, image.logical_bytes, image.unit_bytes)

    @contextmanager
    def _lease(self: Self, *, parent: bool = False) -> Iterator[tuple[Image, Decoder]]:
        if not self._busy.acquire(blocking=False):
            raise RuntimeError('CHD reader is already in use')
        try:
            image, decoder = self._image, self._decoder
            if image is None or decoder is None:
                raise ValueError('I/O operation on closed parent CHD' if parent else 'I/O operation on closed CHD')
            with ExitStack() as stack:
                if self._parent is not None:
                    stack.enter_context(self._parent._lease(parent=True))
                yield image, decoder
        finally:
            self._busy.release()

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, exc_type: type[BaseException] | None, exc_value: BaseException | None, traceback: TracebackType | None) -> None:
        self.close()

    @property
    def closed(self: Self) -> bool:
        return self._image is None

    @property
    def parent(self: Self) -> ChdReader | None:
        return self._parent

    @property
    def version(self: Self) -> int:
        return self._geometry[0]

    @property
    def hunk_bytes(self: Self) -> int:
        return self._geometry[1]

    @property
    def hunk_count(self: Self) -> int:
        return self._geometry[2]

    @property
    def logical_bytes(self: Self) -> int:
        return self._geometry[3]

    @property
    def unit_bytes(self: Self) -> int:
        return self._geometry[4]

    def _check_index(self: Self, index: int) -> None:
        if not 0 <= index < self.hunk_count:
            raise IndexError('CHD hunk index out of range')

    def _check_open(self: Self) -> None:
        if self.closed:
            raise ValueError('I/O operation on closed CHD')

    def read_hunk(self: Self, index: int, /) -> bytes:
        '''Decode a complete hunk or raise ChdError if it cannot be decoded.'''
        self._check_open()
        self._check_index(index)
        index = as_index(index)
        with self._lease() as (_, decoder):
            return decoder.read_hunk(index)

    def read_hunks(
        self: Self, indices: Iterable[int], /, *, checksums: Iterable[int | None] | None = None, threads: int = 1,
    ) -> list[bytes | None]:
        '''Decode hunks in request order on up to four threads.

           An invalid hunk or checksum mismatch produces None in that slot.
           Exceptions from the input stream are raised to the caller.
        '''
        self._check_open()
        requested = list(map(as_index, indices))
        for index in requested:
            self._check_index(index)
        if threads < 1:
            raise ValueError('The number of threads must be at least one')
        expected = [None] * len(requested) if checksums is None else list(checksums)
        if len(expected) != len(requested):
            raise ValueError('There must be one checksum for each CHD hunk')
        if any(value is not None and not 0 <= value <= 0xffff for value in expected):
            raise ValueError('CHD hunk checksum out of range')
        requests = list(zip(requested, expected, strict=True))
        workers = min(threads, len(requests), 4)
        with self._lease() as (image, decoder):
            cached = image.prefetch(requested)
            if workers <= 1:
                return decoder.read_hunks(requests, cached)
            size = -(-len(requests) // workers)
            with ThreadPoolExecutor(max_workers=workers - 1) as pool:
                jobs = [
                    pool.submit(image.decoder().read_hunks, requests[start:start + size], cached)
                    for start in range(size, len(requests), size)
                ]
                result = decoder.read_hunks(requests[:size], cached)
                for job in jobs:
                    result.extend(job.result())
                return result

    def close(self: Self) -> None:
        '''Release the decoder without closing the caller's stream or parent.'''
        if not self._busy.acquire(blocking=False):
            raise RuntimeError('CHD reader is already in use')
        try:
            self._image = self._decoder = self._stream = None
        finally:
            self._busy.release()
