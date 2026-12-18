# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Parsing of CPCEMU DSK and extended DSK disk images.

   Both start with a 0x100-byte disk information block: a 34-byte identification string
   (‘MV - CPCEMU Disk-File\\r\\nDisk-Info\\r\\n’ for DSK, ‘EXTENDED CPC DSK File\\r\\nDisk-Info\\r\\n’
   for extended DSK), the 14-byte name of the creator, the number of tracks and of sides,
   and, for DSK, the size of every track including its information block, or, for extended
   DSK, the high byte of the size of each track at offset 0x34, in the order cylinder by
   cylinder and side by side, with 0 for unformatted tracks that are not stored.

   Each stored track starts with a 0x100-byte track information block: ‘Track-Info\\r\\n’, the
   cylinder and side numbers at 0x10 and 0x11, the sector size code at 0x14, the number of
   sectors at 0x15, the gap length and filler byte, and, from 0x18, 8 bytes per sector
   (cylinder, head, record, size code, FDC status registers 1 and 2, and, for extended DSK,
   the length of the sector data). The data of the sectors follows in the same order. For
   DSK, every sector holds 128 × 2^N bytes for the size code N of the track.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

lazy from ...rom.fs._filesystem import _Extent, _Stream
lazy from ...util import preserve_stream_position

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

DSK_MAGIC: Final = b'MV - CPC'
EDSK_MAGIC: Final = b'EXTENDED CPC DSK File\r\nDisk-Info\r\n'
_TRACK_MAGIC: Final = b'Track-Info'
_BLOCK: Final = 0x100


@dataclass(frozen=True, slots=True, kw_only=True)
class DSKSector:
    '''A sector of a DSK image, with the offset of its data within the file.'''
    cylinder: int
    head: int
    record: int
    size_code: int
    status1: int
    status2: int
    offset: int
    size: int


@dataclass(frozen=True, slots=True, kw_only=True)
class DSKImage:
    '''The structure of a DSK or extended DSK image.'''
    extended: bool
    creator: str
    tracks: int
    sides: int
    track_map: frozendict[tuple[int, int], tuple[DSKSector, ...]]

    def stream(self: Self, source: ROBinary, *, sidedness: int, first: int, sectors: int, sector_size: int) -> _Stream:
        '''Present the sectors with records `first` to `first + sectors - 1` of each track as a stream in logical track order.

           `sidedness` gives the order of the tracks: 0 for side 0 only, 1 for alternating sides
           (cylinder 0 side 0, cylinder 0 side 1, cylinder 1 side 0, ...), and 2 for all of
           side 0 followed by side 1 in reverse (up and over). Missing tracks and sectors, and
           data beyond the data recorded for a sector, read as zeros.'''
        match sidedness:
            case 0:
                order = [(track, 0) for track in range(self.tracks)]
            case 1:
                order = [(track, side) for track in range(self.tracks) for side in (0, 1)]
            case _:
                order = [(track, 0) for track in range(self.tracks)] + [(track, 1) for track in reversed(range(self.tracks))]
        extents = []
        for key in order:
            by_record: dict[int, DSKSector] = {}
            for sector in self.track_map.get(key, ()):
                by_record.setdefault(sector.record, sector)
            for record in range(first, first + sectors):
                found = by_record.get(record)
                length = min(found.size, sector_size) if found is not None else 0
                if found is not None and length:
                    extents.append(_Extent(start=found.offset, size=length))
                if length < sector_size:
                    extents.append(_Extent(start=None, size=sector_size - length))
        return _Stream(source, tuple(extents), '')


def is_dsk_container(source: ROBinary) -> bool:
    '''Check for a CPCEMU disk header before treating the file as raw sectors.'''
    with preserve_stream_position(source):
        source.seek(0)
        prefix = source.read(len(EDSK_MAGIC))
    return prefix.startswith((DSK_MAGIC, EDSK_MAGIC))


def read_dsk(source: ROBinary) -> DSKImage:
    '''Parse a DSK or extended DSK image, raising ValueError if it is invalid.'''
    size = source.seek(0, 2)
    source.seek(0)
    header = source.read(_BLOCK)
    if len(header) < _BLOCK:
        raise ValueError('Truncated DSK header')
    extended = header.startswith(EDSK_MAGIC)
    if not extended and not header.startswith(DSK_MAGIC):
        raise ValueError('Missing DSK identification')
    tracks, sides = header[0x30], header[0x31]
    if not tracks or sides not in (1, 2):
        raise ValueError('Invalid DSK geometry')
    track_count = tracks * sides
    if extended:
        table_end = 0x34 + track_count
        if table_end > _BLOCK:
            raise ValueError('Extended DSK track-size table exceeds the header')
        sizes = [blocks * _BLOCK for blocks in header[0x34:table_end]]
    else:
        sizes = [int.from_bytes(header[0x32:0x34], 'little')] * track_count
    track_map: dict[tuple[int, int], tuple[DSKSector, ...]] = {}
    offset = _BLOCK
    for index, track_size in enumerate(sizes):
        if not track_size and extended:
            continue
        if track_size < _BLOCK or offset + track_size > size:
            raise ValueError('DSK track outside image')
        source.seek(offset)
        info = source.read(_BLOCK)
        if len(info) != _BLOCK or not info.startswith(_TRACK_MAGIC):
            raise ValueError('Missing DSK track information block')
        count = info[0x15]
        if 0x18 + count * 8 > _BLOCK:
            raise ValueError('Too many sectors in DSK track')
        position = offset + _BLOCK
        sectors = []
        for number in range(count):
            entry = info[0x18 + number * 8:0x20 + number * 8]
            length = int.from_bytes(entry[6:8], 'little') if extended else 0x80 << min(info[0x14], 6)
            if position + length > offset + track_size:
                raise ValueError('DSK sector outside track')
            sectors.append(DSKSector(
                cylinder=entry[0], head=entry[1], record=entry[2], size_code=entry[3], status1=entry[4], status2=entry[5],
                offset=position, size=length,
            ))
            position += length
        track_map[divmod(index, sides)] = tuple(sectors)
        offset += track_size
    return DSKImage(
        extended=extended, creator=header[0x22:0x30].decode('latin-1').rstrip('\0 '), tracks=tracks, sides=sides,
        track_map=frozendict(track_map),
    )
