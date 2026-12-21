# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared sector geometry for IBM PC CPCEMU DSK images.'''

from typing import TYPE_CHECKING

from ._floppy import MAX_FLOPPY, MIN_FLOPPY, SECTOR_SIZE, FloppyGeometry

if TYPE_CHECKING:
    from typing import Final

    from ..amstrad._dsk import DSKImage


MAX_DSK_SIZE: Final = 256 + 255 * 2 * 65535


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


def transcode_dsk(data: bytes, *, extended: bool) -> bytes:
    '''Translate a validated DSK container without changing recorded sector contents or status.'''
    header = bytearray(data[:256])
    tracks = header[0x30] * header[0x31]
    if tracks > 256 - 0x34:
        raise ValueError('Track count cannot be represented as extended DSK')
    if extended:
        sizes = (int.from_bytes(header[0x32:0x34], 'little'),) * tracks
        padded = -(-sizes[0] // 256) * 256
        if padded > 255 * 256:
            raise ValueError('Track allocation cannot be represented as extended DSK')
        block_sizes = bytes((padded // 256,)) * tracks
        if any(header[0x34:0x34 + tracks]) and header[0x34:0x34 + tracks] != block_sizes:
            raise ValueError('Conversion would overwrite reserved DSK header data')
        header[:34] = b'EXTENDED CPC DSK File\r\nDisk-Info\r\n'
        header[0x32:0x34] = bytes(2)
        header[0x34:0x34 + tracks] = block_sizes
    else:
        sizes = tuple(blocks * 256 for blocks in header[0x34:0x34 + tracks])
        if not all(sizes):
            raise ValueError('Standard DSK cannot represent an unformatted extended track')
        padded = max(sizes)
        track_size = padded.to_bytes(2, 'little')
        if any(header[0x32:0x34]) and header[0x32:0x34] != track_size:
            raise ValueError('Conversion would overwrite reserved extended DSK header data')
        header[:34] = b'MV - CPCEMU Disk-File\r\nDisk-Info\r\n'
        header[0x32:0x34] = track_size
        header[0x34:0x34 + tracks] = bytes(tracks)

    position = 256
    image = bytearray(header)
    for size in sizes:
        track = bytearray(data[position:position + size])
        count = track[0x15]
        if track[0x14] > 6:
            raise ValueError('Unsupported DSK track sector size')
        expected = (128 << track[0x14]).to_bytes(2, 'little')
        for index in range(count):
            offset = 0x1e + 8 * index
            recorded = track[offset:offset + 2]
            if extended:
                if any(recorded) and recorded != expected:
                    raise ValueError('Conversion would overwrite reserved DSK sector data')
                track[offset:offset + 2] = expected
            else:
                if recorded != expected:
                    raise ValueError('Standard DSK cannot represent the extended sector lengths')
                track[offset:offset + 2] = bytes(2)
        image.extend(track.ljust(padded, b'\0'))
        position += size
    if any(data[position:]):
        raise ValueError('Conversion would discard DSK trailing metadata')
    image.extend(data[position:])
    return bytes(image)
