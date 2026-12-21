# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''IBM PC sector layouts in HxC MFM track captures.'''

from binascii import crc_hqx
from typing import TYPE_CHECKING, cast

from ._floppy import MAX_FLOPPY, MIN_FLOPPY, SECTOR_SIZE, FloppyGeometry, bpb_geometry, mfm_bitrate
from .._helpers.mfm import MFM_HEADER_SIZE, MFM_HEADER_STRUCT, MFM_TRACK_ENTRY_STRUCT
lazy from .._helpers.mfm import read_mfm_track_sectors
lazy from ...util import preserve_stream_position

if TYPE_CHECKING:
    from typing import Final

    from .._helpers.mfm import MFMHeader
    from ...types.file import ROBinary


def timing(header: MFMHeader) -> tuple[int, int, int]:
    '''Return revolution speed, bitrate in kbit/s, and interface type.'''
    _magic, _tracks, _sides, rpm, rate, interface, _table = MFM_HEADER_STRUCT.unpack(cast(bytes, header.fields['MFM header']))
    return rpm, rate, interface


def _track(source: ROBinary, header: MFMHeader, cylinder: int, head: int) -> frozendict[int, bytes]:
    offset, size = header.track_table.get((cylinder, head), (0, 0))
    if not 0 < size <= 0x20000:
        return frozendict()
    return read_mfm_track_sectors(source, offset, size)


def _regular_track(sectors: frozendict[int, bytes], count: int) -> bool:
    return set(sectors) == set(range(1, count + 1)) and all(len(data) == SECTOR_SIZE for data in sectors.values())


def _geometry(header: MFMHeader, first: frozendict[int, bytes]) -> FloppyGeometry | None:
    geometry = FloppyGeometry(header.tracks, header.sides, len(first))
    if not 1 <= header.tracks <= 128 or not MIN_FLOPPY <= geometry.bytes <= MAX_FLOPPY:
        return None
    if not 1 <= geometry.sectors <= 63 or not _regular_track(first, geometry.sectors):
        return None
    return geometry


def matches_pc(source: ROBinary, header: MFMHeader) -> bool:
    '''Identify PC sector geometry and compatible HxC interface settings.'''
    _rpm, _rate, interface = timing(header)
    if interface not in (0, 1, 7, 0xff):
        return False
    with preserve_stream_position(source):
        first = _track(source, header, 0, 0)
    geometry = _geometry(header, first)
    if geometry is None:
        return False
    return interface in (0, 1) or bpb_geometry(first[1], geometry.bytes) == geometry


def decode_disk(source: ROBinary, header: MFMHeader) -> tuple[FloppyGeometry, bytes] | None:
    '''Decode a complete rectangular 512-byte layout when one is present.'''
    with preserve_stream_position(source):
        first = _track(source, header, 0, 0)
        geometry = _geometry(header, first)
        if geometry is None or len(header.track_table) != header.tracks * header.sides:
            return None
        data = bytearray()
        for cylinder in range(geometry.cylinders):
            for head in range(geometry.heads):
                sectors = first if (cylinder, head) == (0, 0) else _track(source, header, cylinder, head)
                if not _regular_track(sectors, geometry.sectors):
                    return None
                for record in range(1, geometry.sectors + 1):
                    data.extend(sectors[record])
    return geometry, bytes(data)


def _mfm_word(value: int, previous: int) -> bytes:
    word = 0
    for index in range(7, -1, -1):
        bit = (value >> index) & 1
        clock = 1 - (bit | previous)
        word = (word << 2) | (clock << 1) | bit
        previous = bit
    return word.to_bytes(2, 'big')


_WORDS: Final = tuple(tuple(_mfm_word(value, bit) for value in range(256)) for bit in (0, 1))


def _encode_track(cylinder: int, head: int, data: bytes, length: int, *, data_gap: int) -> bytes:
    encoded = bytearray()
    previous = 0

    def put(values: bytes) -> None:
        nonlocal previous
        for value in values:
            encoded.extend(_WORDS[previous][value])
            previous = value & 1

    def address_mark(value: bytes) -> None:
        nonlocal previous
        put(bytes(12))
        encoded.extend(b'\x44\x89' * 3)
        previous = 1
        checksum = crc_hqx(b'\xa1' * 3 + value, 0xffff).to_bytes(2, 'big')
        put(value + checksum)

    put(b'\x4e' * 80 + bytes(12))
    encoded.extend(b'\x52\x24' * 3)
    previous = 0
    put(b'\xfc' + b'\x4e' * 50)
    for offset in range(0, len(data), SECTOR_SIZE):
        address_mark(bytes((0xfe, cylinder, head, offset // SECTOR_SIZE + 1, 2)))
        put(b'\x4e' * 22)
        address_mark(b'\xfb' + data[offset:offset + SECTOR_SIZE])
        put(b'\x4e' * data_gap)
    if len(encoded) > length:
        raise ValueError('Floppy sectors do not fit in one HxC MFM track revolution')
    put(b'\x4e' * ((length - len(encoded)) // 2))
    return bytes(encoded)


def encode_disk(geometry: FloppyGeometry, data: bytes) -> bytes:
    '''Encode complete IBM PC sectors into one standard MFM revolution per track.'''
    if len(data) != geometry.bytes:
        raise ValueError('Sector image size does not match its geometry')
    rate = mfm_bitrate(geometry)
    data_gap = 12 if rate == 500 and geometry.sectors > 18 else 0x4e
    rpm = 360 if geometry == FloppyGeometry(80, 2, 15) else 300
    length = 2 * (rate * 1000 * 60 // (rpm * 8))
    count = geometry.cylinders * geometry.heads
    header = MFM_HEADER_STRUCT.pack(
        b'HXCMFM\0', geometry.cylinders, geometry.heads, rpm, rate, int(rate >= 500), MFM_HEADER_SIZE,
    )
    table = bytearray()
    tracks = bytearray()
    start = len(header) + count * MFM_TRACK_ENTRY_STRUCT.size
    track_size = geometry.sectors * SECTOR_SIZE
    for index in range(count):
        cylinder, head = divmod(index, geometry.heads)
        track = _encode_track(cylinder, head, data[index * track_size:(index + 1) * track_size], length, data_gap=data_gap)
        table.extend(MFM_TRACK_ENTRY_STRUCT.pack(cylinder, head, len(track), start + len(tracks)))
        tracks.extend(track)
    return header + bytes(table) + bytes(tracks)
