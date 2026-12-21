# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared sector geometry for IBM PC CPCEMU DSK images.'''

from typing import TYPE_CHECKING

from ._floppy import MAX_FLOPPY, MIN_FLOPPY, SECTOR_SIZE, FloppyGeometry

if TYPE_CHECKING:
    from ..amstrad._dsk import DSKImage


def dsk_geometry(dsk: DSKImage) -> FloppyGeometry | None:
    '''Identify a rectangular disk that can be presented in logical order.'''
    track = dsk.track_map.get((0, 0), ())
    if not 1 <= len(track) <= 63 or len(dsk.track_map) != dsk.tracks * dsk.sides:
        return None
    geometry = FloppyGeometry(dsk.tracks, dsk.sides, len(track))
    if not MIN_FLOPPY <= geometry.bytes <= MAX_FLOPPY:
        return None
    records = set(range(1, geometry.sectors + 1))
    for (cylinder, head), sectors in dsk.track_map.items():
        if len(sectors) != geometry.sectors or {sector.record for sector in sectors} != records:
            return None
        if any((sector.cylinder, sector.head, sector.size_code, sector.size) != (cylinder, head, 2, SECTOR_SIZE) for sector in sectors):
            return None
    return geometry


def encode_dsk(geometry: FloppyGeometry, data: bytes) -> bytes:
    '''Encode a regular PC sector image in standard CPCEMU DSK.'''
    cylinders, heads, sectors = geometry.cylinders, geometry.heads, geometry.sectors
    if not 1 <= sectors <= 29 or len(data) != geometry.bytes:
        raise ValueError('Floppy geometry cannot be represented as standard DSK')
    track_bytes = sectors * SECTOR_SIZE
    image = bytearray(256)
    image[:34] = b'MV - CPCEMU Disk-File\r\nDisk-Info\r\n'
    image[0x30:0x34] = bytes((cylinders, heads)) + (256 + track_bytes).to_bytes(2, 'little')
    for track in range(cylinders * heads):
        cylinder, head = divmod(track, heads)
        header = bytearray(256)
        header[:12] = b'Track-Info\r\n'
        header[0x10:0x18] = bytes((cylinder, head, 0, 0, 2, sectors, 0x4e, 0xe5))
        for index in range(sectors):
            offset = 0x18 + index * 8
            header[offset:offset + 8] = bytes((cylinder, head, index + 1, 2, 0, 0, 0, 0))
        start = track * track_bytes
        image.extend(header)
        image.extend(data[start:start + track_bytes])
    return bytes(image)
