# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Seekable input for archives stored as consecutive files.'''

from io import BufferedIOBase
from typing import TYPE_CHECKING, Self
lazy from bisect import bisect_right
lazy from itertools import accumulate, count

lazy from ...util import open_shared, record_path_dependency

if TYPE_CHECKING:
    from pathlib import Path
    from typing import BinaryIO


def numbered_paths(first: Path) -> tuple[Path, ...]:
    '''Find the contiguous sequence beginning at a .001 volume.'''
    paths = [first]
    stem = first.name.removesuffix('.001')
    for number in count(2):
        path = first.with_name(f'{stem}.{number:03d}')
        record_path_dependency(path)
        if not path.is_file():
            break
        paths.append(path)
    return tuple(paths)


class VolumeFile(BufferedIOBase):
    '''Read across volume boundaries with one open volume at a time.

       Each instance has its own position and is used by only one reader at a time.
       A short replacement tail can supply normalized archive metadata.
    '''

    __slots__ = ('_paths', '_ends', '_offset', '_file', '_volume', '_tail_offset', '_tail')

    def __init__(self: Self, paths: tuple[Path, ...]) -> None:
        self._paths = paths
        for path in paths:
            record_path_dependency(path)
        self._ends = tuple(accumulate(path.stat().st_size for path in paths))
        self._offset = 0
        self._file: BinaryIO | None = None
        self._volume = -1
        self._tail_offset = self._ends[-1]
        self._tail = b''

    @property
    def starts(self: Self) -> tuple[int, ...]:
        '''Return the starting logical offset of each volume.'''
        return (0, *self._ends[:-1])

    def replace_tail(self: Self, offset: int, data: bytes) -> None:
        self._tail_offset = offset
        self._tail = data

    def readable(self: Self) -> bool:
        return True

    def seekable(self: Self) -> bool:
        return True

    def tell(self: Self) -> int:
        return self.seek(0, 1)

    def seek(self: Self, offset: int, whence: int = 0, /) -> int:
        if self.closed:
            raise ValueError('Volume stream is closed')
        match whence:
            case 0:
                position = offset
            case 1:
                position = self._offset + offset
            case 2:
                position = self._tail_offset + len(self._tail) + offset
            case _:
                raise ValueError(f'Invalid whence value: {whence}')
        if position < 0:
            raise OSError('A volume stream cannot seek before its start')
        self._offset = position
        return position

    def read(self: Self, size: int | None = -1, /) -> bytes:
        if self.closed:
            raise ValueError('Volume stream is closed')
        end = self._tail_offset + len(self._tail)
        if size is not None and size >= 0:
            end = min(end, self._offset + size)
        data = bytearray()
        while self._offset < min(end, self._tail_offset):
            index = bisect_right(self._ends, self._offset)
            if self._file is None or index != self._volume:
                if self._file is not None:
                    self._file.close()
                    self._file = None
                self._file = open_shared(self._paths[index])
                self._volume = index
            self._file.seek(self._offset - (self._ends[index - 1] if index else 0))
            count = min(end, self._tail_offset, self._ends[index]) - self._offset
            chunk = self._file.read(count)
            if len(chunk) != count:
                raise OSError('An archive volume was truncated while reading it')
            data.extend(chunk)
            self._offset += count
        if self._offset < end:
            data.extend(self._tail[self._offset - self._tail_offset:end - self._tail_offset])
            self._offset = end
        return bytes(data)

    def close(self: Self) -> None:
        try:
            if self._file is not None:
                self._file.close()
                self._file = None
        finally:
            super().close()
