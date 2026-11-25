# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Internal byte extent readers and lazy directory mappings for ROM filesystems.'''

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy from threading import RLock

from ..base import ROMFSDir, ROMFSFile, ROMFSImage, ROMPart
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from typing import ClassVar, Self

    from ...types.file import ROBinary


@dataclass(frozen=True, slots=True, kw_only=True)
class _Extent:
    start: int | None
    size: int
    unit: int = 0
    gap: int = 0
    data: bytes | None = None


class _Stream(ROMPart):
    # __weakref__ lets streams be passed to frit.core.util.stream_lock() as the source of other streams, such as images
    # nested in files of other images.
    __slots__ = ('_source', '_source_lock', '_extents', '_size', '_name', '_position', '_stat_metadata', '__weakref__')

    FORMAT: ClassVar[str] = 'Filesystem'

    def __init__(self: Self, source: ROBinary, extents: tuple[_Extent, ...], name: str) -> None:
        self._source = source
        # Shared by every stream reading the same source, including the image, its files, and the streams it reads
        # its own structures through.
        self._source_lock = stream_lock(source)
        self._extents = extents
        self._size = sum(e.size for e in extents)
        self._name = name
        self._position = 0
        self._stat_metadata: dict[str, object] = {}

    @property
    def metadata(self: Self) -> Mapping[str, object]:
        return frozendict(self._stat_metadata)

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.size - self._position)
        if size >= 0:
            remaining = min(size, remaining)
        offset = self._position
        chunks = []
        for extent in self._extents:
            if not remaining:
                break
            if offset >= extent.size:
                offset -= extent.size
                continue
            while remaining and offset < extent.size:
                count = min(remaining, extent.size - offset)
                if extent.data is not None:
                    data = extent.data[offset:offset + count]
                elif extent.start is None:
                    data = bytes(count)
                else:
                    data = self._read_extent(extent, offset, count)
                if not data:
                    raise ValueError(f'Truncated {self.FORMAT} file data')
                chunks.append(data)
                offset += len(data)
                remaining -= len(data)
                self._position += len(data)
            offset = 0
        return b''.join(chunks)

    def _read_extent(self: Self, extent: _Extent, offset: int, count: int) -> bytes:
        assert extent.start is not None
        physical = extent.start + offset
        if extent.unit:
            unit, within = divmod(offset, extent.unit)
            physical += unit * extent.gap
            count = min(count, extent.unit - within)
        with self._source_lock:
            self._source.seek(physical)
            return self._source.read(count)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self._position + offset
            case 2:
                position = self.size + offset
            case _:
                raise ValueError('Invalid seek origin')
        if position < 0:
            raise ValueError('Negative seek position')
        self._position = position
        return position

    def tell(self: Self) -> int:
        return self._position

    @property
    def size(self: Self) -> int:
        return self._size

    @property
    def name(self: Self) -> str:
        return self._name

    def _at(self: Self, offset: int, size: int) -> bytes:
        if offset < 0 or size < 0 or offset + size > self.size:
            raise ValueError(f'{self.FORMAT} extent outside image')
        with self._source_lock:
            self._source.seek(offset)
            chunks = []
            while size:
                chunk = self._source.read(size)
                if not chunk:
                    raise ValueError(f'Truncated {self.FORMAT} metadata')
                chunks.append(chunk)
                size -= len(chunk)
            return b''.join(chunks)


class _Children(Mapping[str, ROMFSDir | ROMFSFile]):
    __slots__ = ('_cache', '_records', '_done', '_lock')

    def __init__(self: Self, records: Iterator[tuple[str, ROMFSDir | ROMFSFile]]) -> None:
        self._cache: dict[str, ROMFSDir | ROMFSFile] = {}
        self._records = records
        self._done = False
        self._lock = RLock()

    def _next(self: Self) -> None:
        try:
            name, child = next(self._records)
        except StopIteration:
            self._done = True
        else:
            self._cache.setdefault(name, child)

    def __getitem__(self: Self, key: str) -> ROMFSDir | ROMFSFile:
        with self._lock:
            while key not in self._cache and not self._done:
                self._next()
            return self._cache[key]

    def __iter__(self: Self) -> Iterator[str]:
        # Fully consume before returning an iterator so simultaneous iterators are safe.
        with self._lock:
            while not self._done:
                self._next()
            return iter(tuple(self._cache))

    def __len__(self: Self) -> int:
        with self._lock:
            while not self._done:
                self._next()
            return len(self._cache)


class _DirectoryReader:
    '''Buffer sequential directory reads for one directory iterator.'''
    __slots__ = ('_buffer', '_offset', '_stream')

    def __init__(self: Self, stream: _Stream) -> None:
        self._stream = stream
        self._buffer = b''
        self._offset = 0

    @property
    def size(self: Self) -> int:
        return self._stream.size

    def tell(self: Self) -> int:
        return self._stream.tell() - len(self._buffer) + self._offset

    def read(self: Self, size: int) -> bytes:
        position = self.tell()
        size = min(size, self.size - position)
        if not size:
            return b''
        if self._offset + size > len(self._buffer):
            count = min(max(size, 16384), self.size - position)
            self._stream.seek(position)
            try:
                self._buffer = self._stream.read(count)
            except (OSError, ValueError):
                # Defer failures in unread data until the parser reaches it.
                self._stream.seek(position)
                self._buffer = b''
                self._offset = 0
                return self._stream.read(size)
            self._offset = 0

        start = self._offset
        self._offset += size
        return self._buffer[start:self._offset]


class _FilesystemFile[Image: ROMFSImage](_Stream, ROMFSFile):
    __slots__ = ('_image',)

    def __init__(self: Self, source: ROBinary, image: Image, extents: tuple[_Extent, ...], name: str) -> None:
        super().__init__(source, extents, name)
        self._image = image

    @property
    def fs_image(self: Self) -> Image:
        return self._image


class _Directory[Image: ROMFSImage](ROMFSDir):
    __slots__ = ('_image', '_name', '_children_map', '_stat_metadata')

    def __init__(self: Self, image: Image, records: Iterator[tuple[str, ROMFSDir | ROMFSFile]], name: str) -> None:
        self._image = image
        self._name = name
        self._children_map = _Children(records)
        self._stat_metadata: dict[str, object] = {}

    @property
    def metadata(self: Self) -> Mapping[str, object]:
        return frozendict(self._stat_metadata)

    @property
    def name(self: Self) -> str:
        return self._name

    @property
    def fs_image(self: Self) -> Image:
        return self._image

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map
