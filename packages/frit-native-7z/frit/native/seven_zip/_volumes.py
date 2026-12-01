# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: LGPL-2.1-or-later

'''Seekable input for archives split into numbered volumes.'''

from contextlib import contextmanager
from typing import TYPE_CHECKING, Protocol, Self
lazy from bisect import bisect_right

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import BinaryIO


class ArchiveSource(Protocol):
    '''Seekable binary input returned by open_source().'''

    __slots__ = ()

    def read(self: Self, size: int = -1, /) -> bytes: ...
    def seek(self: Self, offset: int, whence: int = 0, /) -> int: ...
    def close(self: Self) -> None: ...


class _Volumes:
    '''Read consecutive volumes with at most one open file per reader.

       Each instance has its own position and must be used by one operation at a time.
    '''

    __slots__ = ('_paths', '_ends', '_offset', '_file', '_volume')

    def __init__(self: Self, first: Path) -> None:
        self._paths = [first]
        self._ends = [first.stat().st_size]
        self._offset = 0
        self._file: BinaryIO | None = None
        self._volume = -1
        prefix = first.name.removesuffix('.001')
        number = 2
        while (path := first.with_name(f'{prefix}.{number:03d}')).is_file():
            self._paths.append(path)
            self._ends.append(self._ends[-1] + path.stat().st_size)
            number += 1

    def seek(self: Self, offset: int, whence: int = 0, /) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self._offset + offset
            case 2:
                position = self._ends[-1] + offset
            case _:
                raise ValueError(f'Invalid whence value: {whence}')
        if position < 0:
            raise ValueError('A volume stream cannot seek before its start')
        self._offset = position
        return position

    def read(self: Self, size: int = -1, /) -> bytes:
        remaining = self._ends[-1] - self._offset
        if size >= 0:
            remaining = min(remaining, size)
        data = bytearray()
        while remaining > 0:
            index = bisect_right(self._ends, self._offset)
            if self._file is None or index != self._volume:
                self.close()
                self._file = self._paths[index].open('rb')
                self._volume = index
            start = self._ends[index - 1] if index else 0
            self._file.seek(self._offset - start)
            count = min(remaining, self._ends[index] - self._offset)
            chunk = self._file.read(count)
            if len(chunk) != count:
                raise OSError('A 7-Zip volume was truncated while reading it')
            data.extend(chunk)
            self._offset += count
            remaining -= count
        return bytes(data)

    def close(self: Self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None


@contextmanager
def open_source(path: Path, /) -> Iterator[ArchiveSource]:
    '''Open a 7-Zip file or the first (.001) of its numbered volumes.'''
    if path.suffix != '.001':
        with path.open('rb') as stream:
            yield stream
        return

    volumes = _Volumes(path)
    try:
        yield volumes
    finally:
        volumes.close()
