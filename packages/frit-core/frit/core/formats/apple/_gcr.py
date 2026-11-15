# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Decoding of 16-sector Apple II 5.25-inch disk tracks recorded with 6-and-2 GCR encoding.

   Tracks are decoded from nibble streams, either as stored in NIB images or as read
   from the bit streams of WOZ images. Each sector is located by its address field
   (prologue D5 AA 96, followed by the volume, track, sector and checksum in 4-and-4
   encoding), which is followed by a data field (prologue D5 AA AD, followed by 342
   data nibbles and a checksum nibble). Sectors are placed at the DOS 3.3 logical
   sector number corresponding to their physical sector number, producing an image
   in DOS order.

   13-sector (5-and-3) disks and 3.5-inch disks are not supported.'''

from __future__ import annotations

__lazy_modules__: Final = (
    're',
    'typing',
)

import re

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

SECTORS: Final = 16
SECTOR_SIZE: Final = 0x100
TRACK_SIZE: Final = SECTORS * SECTOR_SIZE

_ADDRESS_PROLOGUE: Final = b'\xd5\xaa\x96'
_DATA_PROLOGUE: Final = b'\xd5\xaa\xad'

# Maximum number of nibbles between the end of an address field and a data prologue.
_DATA_SEARCH: Final = 0x40

# The 64 valid disk nibbles of 6-and-2 encoding, indexed by the 6-bit value they encode.
_WRITE_TABLE: Final = bytes.fromhex(
    '96979a9b9d9e9fa6a7abacadaeafb2b3'
    'b4b5b6b7b9babbbcbdbebfcbcdcecfd3'
    'd6d7d9dadbdcdddedfe5e6e7e9eaebec'
    'edeeeff2f3f4f5f6f7f9fafbfcfdfeff'
)

_READ_TABLE: Final = tuple(_WRITE_TABLE.find(bytes((n,))) for n in range(0x100))

# DOS 3.3 logical sector number for each physical sector number.
_LOGICAL: Final = (0x0, 0x7, 0xe, 0x6, 0xd, 0x5, 0xc, 0x4, 0xb, 0x3, 0xa, 0x2, 0x9, 0x1, 0x8, 0xf)

_NIBBLE: Final = re.compile(r'0*(1[01]{7})')


def _four_and_four(data: bytes) -> int:
    return ((data[0] << 1) | 1) & data[1]


def decode_data_field(nibbles: bytes) -> bytes | None:
    '''Decode the 343 nibbles following a data prologue, returning None if they are invalid.'''
    if len(nibbles) < 0x157:
        return None
    values = []
    previous = 0
    for nibble in nibbles[:0x157]:
        value = _READ_TABLE[nibble]
        if value < 0:
            return None
        previous ^= value
        values.append(previous)
    if values[-1]:
        return None
    auxiliary = values[:0x56]
    data = bytearray(SECTOR_SIZE)
    for index in range(SECTOR_SIZE):
        bits = auxiliary[index % 0x56] >> (index // 0x56 * 2)
        data[index] = (values[0x56 + index] << 2) | ((bits & 1) << 1) | ((bits >> 1) & 1)
    return bytes(data)


def decode_track(nibbles: bytes, track: int) -> dict[int, bytes]:
    '''Decode the sectors of one track, returning a mapping of DOS 3.3 logical sector numbers to data.

       The track is treated as circular. Sectors whose address field names another
       track, or whose fields have invalid checksums, are ignored.'''
    sectors: dict[int, bytes] = {}
    data = nibbles + nibbles
    position = data.find(_ADDRESS_PROLOGUE)
    while 0 <= position < len(nibbles):
        field = data[position + 3:position + 0xb]
        end = position + 0xb
        position = data.find(_ADDRESS_PROLOGUE, position + 3)
        if len(field) < 8:
            break
        volume, number, sector, checksum = (_four_and_four(field[i:i + 2]) for i in range(0, 8, 2))
        if volume ^ number ^ sector ^ checksum or number != track or sector >= SECTORS:
            continue
        offset = data.find(_DATA_PROLOGUE, end, end + _DATA_SEARCH)
        if offset < 0:
            continue
        decoded = decode_data_field(data[offset + 3:offset + 3 + 0x157])
        if decoded is not None:
            sectors.setdefault(_LOGICAL[sector], decoded)
    return sectors


def bits_to_nibbles(data: bytes, bit_count: int) -> bytes:
    '''Convert a circular bit stream, packed most significant bit first, into the nibbles a disk controller would read.

       The stream is read for three revolutions, so that the controller has
       synchronized and no nibble crossing the end of the stream is lost, and the
       result holds the nibbles starting during the second revolution.'''
    if bit_count <= 0:
        return b''
    count = (bit_count + 7) // 8
    bits = format(int.from_bytes(data[:count].ljust(count, b'\0'), 'big'), f'0{count * 8}b')[:bit_count]
    stream = bits * 3
    nibbles = bytearray()
    for match in _NIBBLE.finditer(stream):
        if bit_count <= match.start(1) < 2 * bit_count:
            nibbles.append(int(match.group(1), 2))
    return bytes(nibbles)


def decode_disk(tracks: Sequence[bytes | None]) -> tuple[bytes, int] | None:
    '''Decode the nibble streams of whole tracks into a DOS-order sector image.

       Returns the image and the number of sectors that could not be decoded, which
       are filled with zeros, or None if no sector could be decoded at all.'''
    image = bytearray(len(tracks) * TRACK_SIZE)
    missing = 0
    for number, nibbles in enumerate(tracks):
        sectors = decode_track(nibbles, number) if nibbles else {}
        missing += SECTORS - len(sectors)
        for sector, data in sectors.items():
            offset = number * TRACK_SIZE + sector * SECTOR_SIZE
            image[offset:offset + SECTOR_SIZE] = data
    if missing == len(tracks) * SECTORS:
        return None
    return bytes(image), missing
