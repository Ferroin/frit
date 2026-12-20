# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Chunk streams of NRZI flux pulse disk images in P64 format.

   P64 images follow the P64 chapter of the VICE file formats specification
   and the P64 reader of VICE, with every value little-endian. A 24-byte
   header holding the `P64-1541` signature, the version, which is 0, flags
   telling whether the disk is write protected (bit 0) and double sided (bit
   1), and the size and CRC-32 of the chunk stream is followed by the chunk
   stream. Each chunk starts with a 4-byte signature, the size of its data,
   and the CRC-32 of its data, which is 0 for empty chunks. `HTP` chunks,
   whose fourth signature byte holds the half-track, counting track 1 as
   half-track 2, in its low 7 bits and the side in bit 7, hold the number of
   flux pulses on the half-track and the size of the range-coded pulse data
   that follows them. An empty `DONE` chunk ends the stream, and other chunks
   are ignored.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING
from zlib import crc32

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

#: Signature of P64 images.
MAGIC: Final = b'P64-1541'

#: Size of the header of P64 images.
HEADER_SIZE: Final = 0x18

#: Size of the header of each chunk.
_CHUNK_HEADER_SIZE: Final = 12

#: Size of the pulse count and data size at the start of `HTP` chunks.
_TRACK_HEADER_SIZE: Final = 8

#: Signature of the chunk ending the stream.
_DONE: Final = b'DONE'

#: Signature of half-track chunks, without the half-track byte.
_HALF_TRACK: Final = b'HTP'

#: Range of half-tracks stored by VICE.
FIRST_HALF_TRACK: Final = 2
LAST_HALF_TRACK: Final = 85


@dataclass(frozen=True, slots=True)
class FluxTrack:
    '''A half-track stored in a P64 image.'''
    #: Side of the disk, 0 for the first side and 1 for the second.
    side: int
    #: Half-track number, counting track 1 as half-track 2.
    half_track: int
    #: Number of flux pulses on the half-track.
    pulses: int
    #: Size of the range-coded pulse data.
    size: int


def _u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 4], 'little')


def _half_track(signature: bytes, data: bytes) -> FluxTrack:
    '''Return the half-track stored in an `HTP` chunk.'''
    side, half_track = signature[3] >> 7, signature[3] & 0x7f
    if len(data) < _TRACK_HEADER_SIZE:
        raise ValueError(f'Truncated P64 chunk of half-track {half_track} on side {side}')
    size = _u32(data, 4)
    if _TRACK_HEADER_SIZE + size > len(data):
        raise ValueError(f'Pulse data of half-track {half_track} on side {side} runs past the end of its chunk')
    return FluxTrack(side, half_track, _u32(data, 0), size)


def read_p64(source: ROBinary, size: int) -> tuple[FluxTrack, ...]:
    '''Return the half-tracks stored in a P64 image of `size` bytes, in the order of their chunks.

       Raises ValueError if the header, the chunk stream, or a chunk is
       truncated or has a bad checksum, if a half-track chunk does not hold
       its pulse data, or if a half-track is stored more than once. Chunks
       after the `DONE` chunk and data after the chunk stream are ignored.'''
    source.seek(0)
    header = source.read(HEADER_SIZE)
    if len(header) != HEADER_SIZE:
        raise ValueError('Truncated P64 header')
    stream_size = _u32(header, 0x10)
    if HEADER_SIZE + stream_size > size:
        raise ValueError(f'P64 chunk stream of {stream_size} bytes runs past the end of the image')
    stream = source.read(stream_size)
    if crc32(stream) != _u32(header, 0x14):
        raise ValueError('P64 chunk stream checksum does not match')
    tracks: dict[tuple[int, int], FluxTrack] = {}
    position = 0
    while position < len(stream):
        chunk = stream[position:position + _CHUNK_HEADER_SIZE]
        if len(chunk) != _CHUNK_HEADER_SIZE:
            raise ValueError(f'Truncated P64 chunk header at offset {HEADER_SIZE + position}')
        signature, length = chunk[:4], _u32(chunk, 4)
        position += _CHUNK_HEADER_SIZE
        data = stream[position:position + length]
        position += length
        if len(data) != length:
            raise ValueError(f'P64 chunk {signature!r} runs past the end of the chunk stream')
        if (crc32(data) if data else 0) != _u32(chunk, 8):
            raise ValueError(f'P64 chunk {signature!r} checksum does not match')
        if signature == _DONE:
            break
        if signature[:3] == _HALF_TRACK and FIRST_HALF_TRACK <= signature[3] & 0x7f <= LAST_HALF_TRACK:
            track = _half_track(signature, data)
            if (track.side, track.half_track) in tracks:
                raise ValueError(f'Half-track {track.half_track} on side {track.side} is stored more than once')
            tracks[track.side, track.half_track] = track
    return tuple(tracks.values())
