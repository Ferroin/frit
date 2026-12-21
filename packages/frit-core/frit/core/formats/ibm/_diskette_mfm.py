# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''IBM PC sector layouts in HxC MFM track captures.'''

from typing import TYPE_CHECKING, cast

from ._floppy import MAX_FLOPPY, MIN_FLOPPY, SECTOR_SIZE, FloppyGeometry, bpb_geometry
from .._helpers.mfm import MFM_HEADER_STRUCT
lazy from .._helpers.mfm import read_mfm_track_sectors
lazy from ...util import preserve_stream_position

if TYPE_CHECKING:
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
