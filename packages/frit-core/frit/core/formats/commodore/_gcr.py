# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Track tables of GCR-encoded Commodore disk images.

   G64 and G71 images follow the G64 chapter of the VICE file formats
   specification: a 12-byte header holding the signature, the version, the
   number of half-track entries, and the maximum stored track size is
   followed by a table of 32-bit little-endian file offsets of the stored
   half-tracks and a table of their speed zones. A speed zone below 4 applies
   to the whole half-track, and larger values are file offsets of per-byte
   speed zone data. Each stored half-track starts with its 16-bit
   little-endian size. G71 images store the half-tracks of the second side
   of a disk after those of the first side.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

G64_MAGIC: Final = b'GCR-1541'
G71_MAGIC: Final = b'GCR-1571'
G64_HEADER_SIZE: Final = 0x0c

#: Number of half-track entries per side of G64 and G71 images, enough for 42 tracks and their half-tracks.
SIDE_HALF_TRACKS: Final = 84


@dataclass(frozen=True, slots=True, kw_only=True)
class GCRTrack:
    '''A stored half-track of a GCR disk image.

       `half_track` counts track 1 of each side as half-track 2, and `density`
       is the speed zone of the whole half-track, or None if it varies along
       the half-track. `offset` and `size` locate the GCR data in the image.'''
    side: int
    half_track: int
    density: int | None
    offset: int
    size: int


def _u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 4], 'little')


def read_g64(source: ROBinary, size: int) -> tuple[GCRTrack, ...]:
    '''Return the stored half-tracks of a G64 or G71 image of `size` bytes.

       Raises ValueError if the track tables or any stored half-track or speed
       zone data do not fit in the image, or if a stored half-track is larger
       than the maximum size given in the header.'''
    source.seek(0)
    header = source.read(G64_HEADER_SIZE)
    if len(header) != G64_HEADER_SIZE:
        raise ValueError('Truncated G64 header')
    entries = header[9]
    maximum = int.from_bytes(header[0x0a:0x0c], 'little')
    tables = source.read(entries * 8)
    if len(tables) != entries * 8:
        raise ValueError('Truncated G64 track tables')
    tracks = []
    for index in range(entries):
        offset = _u32(tables, index * 4)
        speed = _u32(tables, (entries + index) * 4)
        if not offset:
            continue
        source.seek(offset)
        length = source.read(2)
        if len(length) != 2:
            raise ValueError(f'Half-track entry {index} starts past the end of the image')
        track_size = int.from_bytes(length, 'little')
        if track_size > maximum:
            raise ValueError(f'Half-track entry {index} holds {track_size} bytes, more than the maximum of {maximum}')
        if offset + 2 + track_size > size:
            raise ValueError(f'Half-track entry {index} runs past the end of the image')
        if speed >= 4 and speed + (track_size + 3) // 4 > size:
            raise ValueError(f'Speed zone data of half-track entry {index} runs past the end of the image')
        side, half_track = divmod(index, SIDE_HALF_TRACKS)
        tracks.append(GCRTrack(
            side=side,
            half_track=half_track + 2,
            density=speed if speed < 4 else None,
            offset=offset + 2,
            size=track_size,
        ))
    return tuple(tracks)
