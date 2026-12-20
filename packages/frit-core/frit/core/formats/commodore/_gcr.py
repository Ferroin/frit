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
   of a disk after those of the first side.

   Sectors are decoded following the 1541 track layout. Each GCR byte encodes
   a nibble as 5 bits, so that two of them hold a byte. A sync mark of at
   least 10 consecutive 1 bits precedes each block. A header block holds
   $08, the checksum, the sector, the track, the two disk ID bytes, and two
   $0F bytes, where the checksum is the exclusive or of the sector, track,
   and ID bytes. The data block of the sector follows the header block after
   another sync mark, holding $07, the 256 bytes of the sector, and their
   exclusive or.'''

import re

from dataclasses import dataclass
from functools import reduce
from operator import xor
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final

    from ._cbmdos import Geometry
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


#: 5-bit GCR codes of the nibbles $0 to $F.
_GCR_CODES: Final = (0x0a, 0x0b, 0x12, 0x13, 0x0e, 0x0f, 0x16, 0x17, 0x09, 0x19, 0x1a, 0x1b, 0x0d, 0x1d, 0x1e, 0x15)

#: The bytes encoded by each valid pair of GCR codes, written as strings of 10 bits.
_DECODE: Final = frozendict({f'{_GCR_CODES[byte >> 4]:05b}{_GCR_CODES[byte & 0x0f]:05b}': byte for byte in range(0x100)})

_SYNC: Final = re.compile('1{10,}')
_HEADER_MARK: Final = 0x08
_DATA_MARK: Final = 0x07
_HEADER_SIZE: Final = 8
_DATA_SIZE: Final = 0x102
_SECTOR_SIZE: Final = 0x100

#: Number of bits after the end of a revolution searched for blocks that wrap around to the start of a track.
_WRAP_BITS: Final = (_HEADER_SIZE + _DATA_SIZE + 0x40) * 10


def _decode(bits: str, start: int, count: int) -> bytes | None:
    '''Decode `count` bytes from the GCR bits starting at `start`, or return None if any of them is invalid.'''
    out = bytearray(count)
    for index in range(count):
        position = start + index * 10
        byte = _DECODE.get(bits[position:position + 10])
        if byte is None:
            return None
        out[index] = byte
    return bytes(out)


def decode_track(data: bytes, track: int, *, circular: bool) -> dict[int, bytes]:
    '''Decode the sectors of `track` from its GCR data.

       Returns the data of each sector whose header names the track and whose
       header and data checksums are correct, keeping the first copy of each.
       With `circular`, the data holds one revolution of the track, and blocks
       wrapping around from its end to its start are decoded as well.'''
    size = len(data) * 8
    bits = f'{int.from_bytes(data, "big"):0{size}b}' if data else ''
    if circular:
        bits += bits[:_WRAP_BITS]
    sectors: dict[int, bytes] = {}
    pending: int | None = None
    for sync in _SYNC.finditer(bits):
        start = sync.end()
        mark = _decode(bits, start, 1)
        if mark == bytes((_HEADER_MARK,)) and sync.start() < size:
            header = _decode(bits, start, _HEADER_SIZE)
            valid = header is not None and header[1] == reduce(xor, header[2:6]) and header[3] == track
            pending = header[2] if valid and header is not None else None
        elif mark == bytes((_DATA_MARK,)) and pending is not None:
            block = _decode(bits, start, _DATA_SIZE)
            if block is not None and block[-1] == reduce(xor, block[1:-1]):
                sectors.setdefault(pending, block[1:-1])
            pending = None
        else:
            pending = None
    return sectors


def decode_tracks(tracks: Mapping[int, bytes], *, circular: bool) -> dict[int, dict[int, bytes]]:
    '''Decode the sectors of each track from its GCR data, keyed by track number, leaving out tracks without any.'''
    decoded = {track: decode_track(data, track, circular=circular) for track, data in tracks.items()}
    return {track: sectors for track, sectors in decoded.items() if sectors}


def build_image(tracks: Mapping[int, Mapping[int, bytes]], geometry: Geometry) -> tuple[bytes, int]:
    '''Build the sector data of a disk from its decoded sectors, keyed by track and sector number.

       Returns the sector data, in which sectors that could not be decoded
       hold zeros, and the number of such sectors.'''
    image = bytearray(geometry.size)
    missing = 0
    for track, count in enumerate(geometry.tracks, 1):
        sectors = tracks.get(track, {})
        for sector in range(count):
            if (contents := sectors.get(sector)) is None:
                missing += 1
            else:
                offset = geometry.offset(track, sector)
                image[offset:offset + _SECTOR_SIZE] = contents
    return bytes(image), missing
