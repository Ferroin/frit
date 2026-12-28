# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Seekable access to disc images stored as a sequence of separately decoded blocks.

   BlockImage presents the decoded contents of such an image, such as a compressed or encrypted one, as a stream, and
   block_disc_source() describes it as a disc with a single data track. read_at() and read_extents() read the stored
   blocks.'''

from typing import TYPE_CHECKING

from .cue import CUETrack, CUETrackType
from ..base import ROMFile, ROMPart
lazy from .base import DiscSource
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...types.file import ROBinary

_BLOCK_BATCH_BYTES: Final = 0x10_0000
_MAX_EXTENT_GAP: Final = 0x1000


def read_at(file: ROBinary, offset: int, size: int, *, truncated: str = 'Truncated disc image data') -> bytes:
    with stream_lock(file):
        file.seek(offset)
        data = file.read(size)
    if len(data) != size:
        raise ValueError(truncated)
    return data


def _read_extent_group(file: ROBinary, extents: Sequence[tuple[int, int]], end: int, truncated: str) -> Iterator[bytes]:
    start, size = extents[0]
    if len(extents) == 1:
        yield read_at(file, start, size, truncated=truncated)
        return

    with stream_lock(file):
        file.seek(start)
        data = file.read(end - start)
    for offset, size in extents:
        block = data[offset - start:offset - start + size]
        if len(block) != size:
            block = read_at(file, offset, size, truncated=truncated)
        yield block


def read_extents(
    file: ROBinary, extents: Iterable[tuple[int, int]], *, truncated: str = 'Truncated disc image data',
) -> Iterator[bytes]:
    '''Read indexed (offset, size) extents in order, combining nearby ranges into bounded reads.

       Small gaps can contain alignment padding. Empty extents are yielded without reading the stream.'''
    pending: list[tuple[int, int]] = []
    end = 0
    for offset, size in extents:
        if pending and (not size or not 0 <= offset - end <= _MAX_EXTENT_GAP or offset + size - pending[0][0] > _BLOCK_BATCH_BYTES):
            yield from _read_extent_group(file, pending, end, truncated)
            pending.clear()
        if size:
            pending.append((offset, size))
            end = offset + size
        else:
            yield b''
    if pending:
        yield from _read_extent_group(file, pending, end, truncated)


def raw_part(file: FileObjectInfo) -> ROMFile:
    return ROMFile(file=file.unpatched_file, name=file.path.name)


def block_disc_source(
    file: FileObjectInfo, image: ROMPart, *, track_type: CUETrackType = CUETrackType.MODE1_2048, exact: bool = False,
) -> DiscSource:
    '''Describe a single-file image holding one track of cooked 2048-byte sectors, decoded as `image`.

       `exact` is as described for frit.core.rom.optical.base.DiscSource.'''
    name = file.path.name
    track = CUETrack(image, start=0, size=image.size, number=1, track_type=track_type, file_name=name)
    return DiscSource(
        raw=raw_part(file), files=frozendict({name: image}), separate_files=False,
        tracks=(track,), libretro_source=str(file.path), lbas=(0,), exact=exact,
    )


class BlockImage(ROMPart):
    '''A decoded disc image that reads blocks in batches and caches the last one.

       Each view has its own position and must be used by only one thread at a time.'''
    __slots__ = ('__weakref__', '_block_size', '_size', '_read_blocks', '_name', '_position', '_cache')

    def __init__(
        self: Self, read_blocks: Callable[[int, int], Iterable[bytes]], *, block_size: int, size: int, name: str,
    ) -> None:
        self._read_blocks = read_blocks
        self._block_size = block_size
        self._size = size
        self._name = name
        self._position = 0
        self._cache = (-1, b'')

    @classmethod
    def from_extents(
        cls: type[Self], file: ROBinary, blocks: tuple[tuple[int, int], ...], *,
        block_size: int, size: int, decode: Callable[[bytes, int], bytes], name: str,
    ) -> Self:
        def read_blocks(first: int, count: int) -> Iterator[bytes]:
            for data in read_extents(file, blocks[first:first + count]):
                yield data if len(data) == block_size else decode(data, block_size)

        return cls(read_blocks, block_size=block_size, size=size, name=name)

    def read(self: Self, size: int = -1) -> bytes:
        end = self._size if size < 0 else min(self._size, self._position + size)
        chunks = []
        blocks_per_read = max(1, _BLOCK_BATCH_BYTES // self._block_size)
        while self._position < end:
            index, start = divmod(self._position, self._block_size)
            if index == self._cache[0]:
                count = 1
                blocks: Iterable[bytes] = (self._cache[1],)
            else:
                count = min((end - 1) // self._block_size - index + 1, blocks_per_read)
                blocks = self._read_blocks(index, count)

            for block, data in zip(range(index, index + count), blocks, strict=True):
                if len(data) < min(self._block_size, self._size - block * self._block_size):
                    raise ValueError('Truncated decoded disc block')
                self._cache = (block, data)
                length = min(end - self._position, self._block_size - start)
                chunks.append(data[start:start + length])
                self._position += length
                start = 0
        return b''.join(chunks)

    def tell(self: Self) -> int:
        return self._position

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self._position + offset
            case 2:
                position = self._size + offset
            case _:
                raise ValueError('Invalid seek mode')

        if position < 0:
            raise ValueError('Negative seek position')
        self._position = position
        return position

    @property
    def size(self: Self) -> int:
        return self._size

    @property
    def name(self: Self) -> str:
        return self._name
