# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared HxC MFM floppy disk image header and bitstream helpers.'''

import re
import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy from binascii import crc_hqx

from ...header.core import FixedHeader
from ...header.data import HeaderDataMeta
from ...header.exceptions import BadHeader
from ...header.fields import FieldType, HeaderFieldMeta
lazy from ....util import file_size, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from typing import Final, Self

    from ...header.core import BaseHeader
    from ....types.file import ROBinary

#: Size in bytes of the HxC MFM file header.
MFM_HEADER_SIZE: Final = 19

#: Struct layout of the 19-byte HxC MFM file header.
MFM_HEADER_STRUCT: Final = struct.Struct('<7sHBHHBI')

#: Size in bytes of a single HxC MFM track table entry.
MFM_TRACK_ENTRY_SIZE: Final = 11

#: Struct layout of a single HxC MFM track table entry.
MFM_TRACK_ENTRY_STRUCT: Final = struct.Struct('<HBII')

#: Three MFM-encoded 0xA1 sync bytes with missing clock bits (0x4489 x 3).
_MFM_SYNC_MARK: Final = b'\x44\x89\x44\x89\x44\x89'

#: The decoded sync bytes, which the CRCs of sector IDs and data include.
_CRC_PREFIX: Final = b'\xa1\xa1\xa1'

#: Lookup table extracting the 4 data bits from an MFM-encoded byte.
_MFM_NIBBLE: Final[tuple[int, ...]] = tuple(
    ((byte & 0x40) >> 3) | ((byte & 0x10) >> 2) | ((byte & 0x04) >> 1) | (byte & 0x01)
    for byte in range(0x100)
)


def decode_mfm_bytes(encoded: bytes, offset: int, count: int) -> bytes:
    '''Decode *count* data bytes from MFM-encoded bytes starting at *offset*.'''
    end = offset + count * 2
    if offset < 0 or end > len(encoded):
        raise ValueError('MFM data truncated')
    nibble = _MFM_NIBBLE
    return bytes((nibble[encoded[i]] << 4) | nibble[encoded[i + 1]] for i in range(offset, end, 2))


def read_mfm_track_sectors(file: ROBinary, track_offset: int, track_size: int) -> frozendict[int, bytes]:
    '''Decode standard IBM/ISO MFM sectors from a single HxC MFM track.

       Returns a mapping from sector ID to decoded sector payload bytes.'''
    if track_size <= len(_MFM_SYNC_MARK) + 2:
        return frozendict()
    with stream_lock(file):
        file.seek(track_offset)
        raw = file.read(track_size)
    if len(raw) < track_size:
        return frozendict()

    sectors: dict[int, bytes] = {}
    pending: tuple[int, int] | None = None
    pos = 0
    sync_len = len(_MFM_SYNC_MARK)

    while (idx := raw.find(_MFM_SYNC_MARK, pos)) != -1:
        mark_pos = idx + sync_len
        if mark_pos + 2 > len(raw):
            break
        mark = decode_mfm_bytes(raw, mark_pos, 1)[0]
        body_pos = mark_pos + 2
        if mark == 0xFE:
            if body_pos + 12 <= len(raw):
                _cyl, _head, sector_id, size_code = decode_mfm_bytes(raw, body_pos, 4)
                pending = (sector_id, 128 << size_code) if size_code <= 5 else None
                pos = body_pos + 12
                continue
            break
        if mark in (0xFB, 0xF8) and pending is not None:
            sector_id, sector_size = pending
            pending = None
            data_bytes = sector_size * 2
            if body_pos + data_bytes <= len(raw):
                sectors[sector_id] = decode_mfm_bytes(raw, body_pos, sector_size)
                pos = body_pos + data_bytes
                continue
            break
        pos = body_pos

    return frozendict(sectors)


@dataclass(frozen=True, slots=True, kw_only=True)
class MFMSector:
    '''A sector decoded from an MFM track, where `valid` tells whether the CRC of its data is correct.'''
    cylinder: int
    head: int
    number: int
    size_code: int
    deleted: bool
    valid: bool
    data: bytes


def decode_mfm_sectors(marks: Iterable[int], read: Callable[[int, int], bytes]) -> Iterator[MFMSector]:
    '''Yield the sectors of an MFM track in the order they are recorded.

       `marks` gives the positions of the bytes following the sync marks, and `read` is called with such a position and
       a number of decoded bytes to return.

       Raises ValueError if anything belonging to a sector is missing or unreadable, other than data with a wrong CRC.'''
    pending: bytes | None = None
    for mark in marks:
        kind = read(mark, 1)
        if kind == b'\xfe':
            if pending is not None:
                break
            pending = read(mark, 7)
            if len(pending) != 7 or crc_hqx(_CRC_PREFIX + pending, 0xffff):
                raise ValueError('The MFM track has a sector with an unreadable ID')
        elif kind in (b'\xfb', b'\xf8') and pending is not None:
            _, cylinder, head, number, size_code, _, _ = pending
            pending = None
            size = 128 << size_code if size_code <= 6 else 0
            block = read(mark, size + 3)
            if not size or len(block) != size + 3:
                raise ValueError(f'The data of sector {number} of the MFM track cannot be read')
            yield MFMSector(
                cylinder=cylinder, head=head, number=number, size_code=size_code, deleted=kind == b'\xf8',
                valid=not crc_hqx(_CRC_PREFIX + block, 0xffff), data=block[1:-2],
            )
    if pending is not None:
        raise ValueError(f'Sector {pending[3]} of the MFM track has no data')


def track_reader(track: bytes) -> Callable[[int, int], bytes]:
    '''Return the `read` function of decode_mfm_sectors() for a track holding decoded bytes.'''
    def read(position: int, size: int) -> bytes:
        return track[position:position + size]

    return read


def _sync_positions(raw: bytes) -> Iterator[int]:
    position = 0
    while (index := raw.find(_MFM_SYNC_MARK, position)) != -1:
        position = index + len(_MFM_SYNC_MARK)
        yield position


def read_mfm_track(file: ROBinary, track_offset: int, track_size: int) -> tuple[MFMSector, ...]:
    '''Decode all sectors of a single HxC MFM track, unlike read_mfm_track_sectors(), which skips those it cannot read.

       Raises ValueError as described for decode_mfm_sectors(), and for tracks that are not aligned to whole bytes.'''
    with stream_lock(file):
        file.seek(track_offset)
        raw = file.read(track_size)
    if len(raw) < track_size:
        raise ValueError('The MFM track is truncated')

    # Sync marks cannot occur in anything else, so finding one at another alignment means that it would be missed.
    value = int.from_bytes(raw)
    if any(_MFM_SYNC_MARK in (value >> shift).to_bytes(len(raw)) for shift in range(1, 8)):
        raise ValueError('The MFM track has sectors that are not aligned to whole bytes')

    def read(position: int, size: int) -> bytes:
        return decode_mfm_bytes(raw, position, size)

    return tuple(decode_mfm_sectors(_sync_positions(raw), read))


def mfm_bit_rate(header: MFMHeader) -> int:
    '''Return the data rate in kbit/s recorded in an HxC MFM header.'''
    return cast(int, MFM_HEADER_STRUCT.unpack(cast(bytes, header.fields['MFM header']))[4])


def _mfm_tracks(header: BaseHeader) -> int:
    return cast(MFMHeader, header).tracks


def _mfm_sides(header: BaseHeader) -> int:
    return cast(MFMHeader, header).sides


def _mfm_rpm(header: BaseHeader) -> int:
    return cast(MFMHeader, header).rpm


class MFMHeader(
    FixedHeader,
    name='HxC MFM floppy header',
    regex=re.compile(rb'HXCMFM\x00.{12}', re.DOTALL),
    fields=(HeaderFieldMeta(name='MFM header', type=FieldType.FIXED_STRING, size=MFM_HEADER_SIZE),),
    data=(
        HeaderDataMeta(name='Tracks', parser=_mfm_tracks),
        HeaderDataMeta(name='Sides', parser=_mfm_sides),
        HeaderDataMeta(name='RPM', parser=_mfm_rpm),
    ),
):
    '''19-byte HxC MFM floppy image header and validated track table.'''
    __slots__ = ('_tracks', '_sides', '_rpm', '_track_table')

    @property
    def tracks(self: Self) -> int:
        '''Number of tracks.'''
        return self._tracks

    @property
    def sides(self: Self) -> int:
        '''Number of sides (1 or 2).'''
        return self._sides

    @property
    def rpm(self: Self) -> int:
        '''Floppy rotational speed in RPM.'''
        return self._rpm

    @property
    def track_table(self: Self) -> frozendict[tuple[int, int], tuple[int, int]]:
        '''Mapping of (track, side) to (offset, size) in bytes.'''
        return self._track_table

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            total = file_size(file)
            raw = cast(bytes, self.fields['MFM header'])
            _magic, tracks, sides, rpm, _bitrate, _iftype, table_offset = MFM_HEADER_STRUCT.unpack(raw)
            entry_count = tracks * sides
            table_bytes = entry_count * MFM_TRACK_ENTRY_SIZE
            if tracks == 0 or sides not in (1, 2) or table_offset < MFM_HEADER_SIZE or table_offset + table_bytes > total:
                raise BadHeader('Invalid HxC MFM header geometry or track table offset')
            file.seek(table_offset)
            table_raw = file.read(table_bytes)
        if len(table_raw) < table_bytes:
            raise BadHeader('Truncated HxC MFM track table')
        table: dict[tuple[int, int], tuple[int, int]] = {}
        for offset in range(0, table_bytes, MFM_TRACK_ENTRY_SIZE):
            track_num, side_num, track_size, track_offset = MFM_TRACK_ENTRY_STRUCT.unpack_from(table_raw, offset)
            if side_num >= sides or track_offset + track_size > total or (track_size > 0 and track_offset < MFM_HEADER_SIZE):
                raise BadHeader('Invalid HxC MFM track table entry')
            table[(int(track_num), int(side_num))] = (int(track_offset), int(track_size))
        self._tracks = int(tracks)
        self._sides = int(sides)
        self._rpm = int(rpm)
        self._track_table = frozendict(table)
