# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Reading of RIFF files, for ROM formats stored in the Resource Interchange File Format.

   A RIFF file starts with a 12-byte header: the ID `RIFF`, the size of the
   data that follows the size field, and a four-character form type naming
   the kind of file. The rest of the data is a sequence of chunks, each
   consisting of a four-character chunk ID, the size of the chunk data, and
   the chunk data, followed by a pad byte if the size is odd. Sizes are
   little-endian. `RIFX` files have the same structure, but use big-endian
   sizes. `LIST` chunks start with a four-character list type, and the rest
   of their data is another sequence of chunks, which read_list() reads.

   The structure is described in the Microsoft Multimedia Programmer's
   Reference, and in the IBM and Microsoft Multimedia Programming Interface
   and Data Specifications 1.0, chapter 2.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import os

from ...types.exceptions import FRITException
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from typing import Final, Self

    from ...types.file import ROBinary

#: The size of the header at the start of a RIFF file: the `RIFF` ID, the data size, and the form type.
RIFF_HEADER_SIZE: Final = 0xc

#: The size of the ID and size fields at the start of each chunk.
CHUNK_HEADER_SIZE: Final = 8

#: The size of the type at the start of the data of a `LIST` chunk.
LIST_TYPE_SIZE: Final = 4

#: The IDs that start RIFF files, mapped to whether their sizes are big-endian.
RIFF_IDS: Final = frozendict({
    b'RIFF': False,
    b'RIFX': True,
})


class NotRIFF(FRITException, ValueError):
    '''Raised when a file does not start with a RIFF or RIFX header.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class RIFFChunk:
    '''A chunk of a RIFF file.

       `id` is the four-byte chunk ID. `offset` is the offset in the file of
       the chunk data, after its ID and size, and `size` is the size of the
       data as recorded in the chunk. `stored` is the number of bytes of the
       data that are present within the data of the enclosing file or list,
       which is less than `size` if the chunk is truncated.'''
    id: bytes
    offset: int
    size: int
    stored: int

    @property
    def name(self: Self) -> str:
        '''The chunk ID as a string, for messages.'''
        return self.id.decode('latin-1')

    @property
    def header_offset(self: Self) -> int:
        '''The offset in the file of the ID of the chunk.'''
        return self.offset - CHUNK_HEADER_SIZE

    @property
    def truncated(self: Self) -> bool:
        '''Whether part of the chunk data is missing.'''
        return self.stored < self.size


@dataclass(kw_only=True, frozen=True, slots=True)
class RIFFChunks:
    '''A sequence of chunks, read by read_riff() or read_list().

       `type` is the form type of a RIFF file or the list type of a `LIST`
       chunk. `big_endian` is True for the chunks of a `RIFX` file. `size`
       is the size of the data recorded in the RIFF header or the `LIST`
       chunk, and `end` is the offset in the file of the end of the data
       the chunks were read from, which is before `offset + size` if the
       data is truncated. `chunks` holds the chunks in file order.
       `problems` describes each way in which the structure is invalid, and
       is empty if it is valid.'''
    type: bytes
    big_endian: bool
    size: int
    end: int
    chunks: tuple[RIFFChunk, ...]
    problems: tuple[str, ...]

    def find(self: Self, chunk_id: bytes) -> tuple[RIFFChunk, ...]:
        '''The chunks with an ID, in file order.'''
        return tuple(filter(lambda x: x.id == chunk_id, self.chunks))


def _read_chunks(file: ROBinary, start: int, end: int, big_endian: bool) -> tuple[tuple[RIFFChunk, ...], tuple[str, ...]]:
    '''Read the chunks from `start` to `end` in a file whose position the caller holds the lock for.'''
    position = start
    chunks = []
    problems = []

    while position < end:
        if end - position < CHUNK_HEADER_SIZE:
            problems.append(f'Truncated chunk header at offset {position:#x}')
            break

        file.seek(position)
        raw = file.read(CHUNK_HEADER_SIZE)

        if len(raw) < CHUNK_HEADER_SIZE:
            problems.append(f'Truncated chunk header at offset {position:#x}')
            break

        size = int.from_bytes(raw[4:], 'big' if big_endian else 'little')
        offset = position + CHUNK_HEADER_SIZE
        chunk = RIFFChunk(id=raw[:4], offset=offset, size=size, stored=min(size, end - offset))
        chunks.append(chunk)

        if chunk.truncated:
            problems.append(f'Chunk {chunk.name!r} at offset {position:#x} extends past the end of the enclosing data')

        position = offset + size + (size & 1)

    return tuple(chunks), tuple(problems)


def read_riff(file: ROBinary) -> RIFFChunks:
    '''Read the header and top-level chunks of a RIFF or RIFX file.

       Chunks are read up to the end of the data given by the size in the
       header, or up to the end of the file if it is shorter, in which case
       this is reported as a problem. Data after the end of the RIFF data
       is ignored. The file is read while holding its
       frit.core.util.stream_lock(), and its position is not preserved.

       Raises NotRIFF if the file does not start with a complete RIFF or
       RIFX header.'''
    with stream_lock(file):
        total = file.seek(0, os.SEEK_END)
        file.seek(0)
        header = file.read(RIFF_HEADER_SIZE)

        if len(header) < RIFF_HEADER_SIZE or header[:4] not in RIFF_IDS:
            raise NotRIFF('File does not start with a RIFF header')

        big_endian = RIFF_IDS[header[:4]]
        size = int.from_bytes(header[4:8], 'big' if big_endian else 'little')
        problems = []

        if size < LIST_TYPE_SIZE:
            problems.append(f'RIFF data size {size} is too small to hold the form type')

        end = min(total, 8 + max(size, LIST_TYPE_SIZE))

        if end < 8 + size:
            problems.append('RIFF data extends past the end of the file')

        chunks, chunk_problems = _read_chunks(file, RIFF_HEADER_SIZE, end, big_endian)

    return RIFFChunks(
        type=header[8:12],
        big_endian=big_endian,
        size=size,
        end=end,
        chunks=chunks,
        problems=tuple(problems) + chunk_problems,
    )


def read_list(file: ROBinary, chunk: RIFFChunk, /, *, big_endian: bool = False) -> RIFFChunks:
    '''Read the chunks of a `LIST` chunk, or of another chunk whose data starts with a type followed by chunks.

       Only the data of the chunk that is present in the file, as given by
       `stored`, is read. `big_endian` must be the value from the RIFFChunks
       the chunk was read from. The file is read while holding its
       frit.core.util.stream_lock(), and its position is not preserved.'''
    problems = []

    if chunk.truncated:
        problems.append(f'Chunk {chunk.name!r} at offset {chunk.header_offset:#x} is truncated')

    if chunk.stored < LIST_TYPE_SIZE:
        problems.append(f'Chunk {chunk.name!r} at offset {chunk.header_offset:#x} is too small to hold a list type')
        return RIFFChunks(type=b'', big_endian=big_endian, size=chunk.size, end=chunk.offset + chunk.stored, chunks=(),
                          problems=tuple(problems))

    end = chunk.offset + chunk.stored

    with stream_lock(file):
        file.seek(chunk.offset)
        list_type = file.read(LIST_TYPE_SIZE)
        chunks, chunk_problems = _read_chunks(file, chunk.offset + LIST_TYPE_SIZE, end, big_endian)

    return RIFFChunks(
        type=list_type,
        big_endian=big_endian,
        size=chunk.size,
        end=end,
        chunks=chunks,
        problems=tuple(problems) + chunk_problems,
    )
