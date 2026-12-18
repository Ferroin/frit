# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared HxC MFM floppy disk image header and bitstream helpers.'''

import re
import struct

from typing import TYPE_CHECKING, cast

from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.exceptions import BadHeader
from ...rom.header.fields import FieldType, HeaderFieldMeta
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from typing import Final, Self

    from ...rom.header.core import BaseHeader
    from ...types.file import ROBinary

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
