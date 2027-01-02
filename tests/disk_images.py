# Copyright (c) 2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builders for synthetic floppy disk images that hold the same sectors in different formats.

   Disks are given as the sectors of each track in the order they are recorded, by cylinder and side.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import struct

lazy from binascii import crc_hqx
lazy from zlib import crc32

lazy from frit.core.rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFM_HEADER_STRUCT, MFM_TRACK_ENTRY_STRUCT
lazy from tests.core.rom.magnetic.disk.d88image import d88

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Self

SYNC = b'\xa1\xa1\xa1'
RAW_SYNC = b'\x44\x89' * 3


@dataclass(frozen=True, slots=True)
class Sector:
    '''A sector, whose ID holds `size_code` if given, or the code for the size of its data.'''
    number: int
    data: bytes
    deleted: bool = False
    bad_crc: bool = False
    size_code: int | None = None

    @property
    def code(self: Self) -> int:
        return (len(self.data) // 128).bit_length() - 1 if self.size_code is None else self.size_code


type Disk = Mapping[tuple[int, int], tuple[Sector, ...]]


def split(data: bytes, *, cylinders: int, sides: int, sectors: int, size: int, first: int = 1) -> Disk:
    '''Split an image into tracks alternating between the sides, recording sectors in reverse order.'''
    return {
        (cylinder, side): tuple(
            Sector(first + index, data[offset:offset + size])
            for index in reversed(range(sectors))
            for offset in (((cylinder * sides + side) * sectors + index) * size,)
        )
        for cylinder in range(cylinders) for side in range(sides)
    }


def _geometry(disk: Disk) -> tuple[int, int]:
    return 1 + max(cylinder for cylinder, _ in disk), 1 + max(side for _, side in disk)


def _blocks(cylinder: int, side: int, sector: Sector) -> tuple[bytes, bytes]:
    '''Return the ID and data of a sector, from their address marks to their CRCs.'''
    sector_id = bytes((0xfe, cylinder, side, sector.number, sector.code))
    data = (b'\xf8' if sector.deleted else b'\xfb') + sector.data
    crc = crc_hqx(SYNC + data, 0xffff) ^ sector.bad_crc
    return sector_id + crc_hqx(SYNC + sector_id, 0xffff).to_bytes(2), data + crc.to_bytes(2)


def _mfm_bits(data: bytes) -> bytes:
    bits = (f'{byte:08b}' for byte in data)
    # The reader ignores the clock bits.
    return b''.join(int(''.join('0' + bit for bit in byte), 2).to_bytes(2) for byte in bits)


def mfm_track(cylinder: int, side: int, sectors: tuple[Sector, ...]) -> bytes:
    '''Build the bitstream of a track.'''
    return b''.join(
        b'\xaa' * 24 + RAW_SYNC + _mfm_bits(block)
        for sector in sectors for block in _blocks(cylinder, side, sector)
    )


def mfm(disk: Disk, *, bit_rate: int = 250) -> bytes:
    '''Build an HxC MFM image.'''
    cylinders, sides = _geometry(disk)
    offset = MFM_HEADER_SIZE + cylinders * sides * MFM_TRACK_ENTRY_STRUCT.size
    table = bytearray()
    body = bytearray()
    for cylinder in range(cylinders):
        for side in range(sides):
            track = mfm_track(cylinder, side, disk.get((cylinder, side), ()))
            table += MFM_TRACK_ENTRY_STRUCT.pack(cylinder, side, len(track), offset + len(body))
            body += track
    return MFM_HEADER_STRUCT.pack(b'HXCMFM\0', cylinders, sides, 300, bit_rate, 7, MFM_HEADER_SIZE) + bytes(table) + bytes(body)


def dmk(disk: Disk, *, track_length: int = 0x1900, double_density: bool = True) -> bytes:
    '''Build a DMK image.'''
    cylinders, sides = _geometry(disk)
    image = bytearray(struct.pack('<BBHB11x', 0, cylinders, track_length, 0 if sides == 2 else 0x10))
    for cylinder in range(cylinders):
        for side in range(sides):
            marks = []
            body = bytearray(128)
            for sector in disk.get((cylinder, side), ()):
                sector_id, data = _blocks(cylinder, side, sector)
                body += bytes(12) + SYNC
                marks.append(len(body) | (0x8000 if double_density else 0))
                body += sector_id + b'\x4e' * 22 + bytes(12) + SYNC + data
            assert len(body) <= track_length
            body[:len(marks) * 2] = struct.pack(f'<{len(marks)}H', *marks)
            image += body.ljust(track_length, b'\x4e')
    return bytes(image)


def udi(disk: Disk) -> bytes:
    '''Build a UDI image.'''
    cylinders, sides = _geometry(disk)
    body = bytearray()
    for cylinder in range(cylinders):
        for side in range(sides):
            data = bytearray()
            clocks = 0
            for sector in disk.get((cylinder, side), ()):
                for block in _blocks(cylinder, side, sector):
                    data += bytes(12)
                    clocks |= 7 << len(data)
                    data += SYNC + block
            body += b'\0' + len(data).to_bytes(2, 'little') + data + clocks.to_bytes((len(data) + 7) // 8, 'little')
    image = struct.pack('<4sIBBBBI', b'UDI!', 16 + len(body), 0, cylinders - 1, sides - 1, 0, 0) + body
    # The checksum is a CRC32 that is not inverted at its end, whose register is shifted as a signed number.
    crc = crc32(image, 0xffffffff)
    return image + crc.to_bytes(4, 'little')


def fdi(disk: Disk) -> bytes:
    '''Build an FDI image.'''
    cylinders, sides = _geometry(disk)
    table = bytearray()
    body = bytearray()
    for cylinder in range(cylinders):
        for side in range(sides):
            sectors = disk.get((cylinder, side), ())
            table += len(body).to_bytes(4, 'little') + bytes((0, 0, len(sectors)))
            offset = 0
            for sector in sectors:
                flags = (0 if sector.bad_crc else 1 << sector.code) | (0x80 if sector.deleted else 0)
                table += struct.pack('<BBBBBH', cylinder, side, sector.number, sector.code, flags, offset)
                body += sector.data
                offset += len(sector.data)
    start = 14 + len(table)
    return struct.pack('<3sBHHHHH', b'FDI', 0, cylinders, sides, start, start, 0) + bytes(table) + bytes(body)


def dsk(disk: Disk, *, extended: bool, status: tuple[int, int] = (0, 0)) -> bytes:
    '''Build a DSK image, with the given FDC status registers 1 and 2 for all sectors.'''
    cylinders, sides = _geometry(disk)
    signature = b'EXTENDED CPC DSK File\r\nDisk-Info\r\n' if extended else b'MV - CPCEMU Disk-File\r\nDisk-Info\r\n'
    header = bytearray(signature.ljust(0x30, b'\0') + bytes((cylinders, sides))).ljust(0x100, b'\0')
    body = bytearray()
    for cylinder in range(cylinders):
        for side in range(sides):
            sectors = disk[cylinder, side]
            track = bytearray(b'Track-Info\r\n'.ljust(0x10, b'\0') + bytes((cylinder, side, 0, 0, sectors[0].code, len(sectors), 0x4e, 0xe5)))
            for sector in sectors:
                track += struct.pack(
                    '<BBBBBBH', cylinder, side, sector.number, sector.code, *status, len(sector.data) if extended else 0,
                )
            block = track.ljust(0x100, b'\0') + b''.join(sector.data for sector in sectors)
            if extended:
                header[0x34 + cylinder * sides + side] = len(block) >> 8
            else:
                header[0x32:0x34] = len(block).to_bytes(2, 'little')
            body += block
    return bytes(header + body)


def d88_image(disk: Disk, *, media: int = 0, density: int = 0, status: int = 0) -> bytes:
    '''Build a D88 image, with the given density and FDC status for all sectors.'''
    cylinders, _ = _geometry(disk)
    tracks: list[bytes | None] = []
    for cylinder in range(cylinders):
        for side in range(2):
            sectors = disk.get((cylinder, side), ())
            tracks.append(b''.join(
                struct.pack(
                    '<BBBBHBBB5xH', cylinder, side, sector.number, sector.code, len(sectors), density, 0x10 if sector.deleted else 0,
                    0xb0 if sector.bad_crc else status, len(sector.data),
                ) + sector.data for sector in sectors
            ) or None)
    return d88(tracks, media=media)
