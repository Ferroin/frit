# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared CAPS / SPS container parser for IPF and CTRaw floppy disk images.'''

import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import zlib

lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

#: 12-byte CAPS signature record including its fixed CRC-32 (0x1CD573BA).
CAPS_MAGIC_RECORD: Final = b'CAPS\x00\x00\x00\x0c\x1c\xd5\x73\xba'

#: Header of every CAPS record: 4-byte ASCII ID, big-endian length, big-endian CRC-32.
CAPS_RECORD_HEADER_SIZE: Final = 12
CAPS_RECORD_HEADER_STRUCT: Final = struct.Struct('>4sII')

#: Expected size of an INFO record.
CAPS_INFO_RECORD_SIZE: Final = 96
CAPS_INFO_BODY_STRUCT: Final = struct.Struct('>12I4I5I')

#: Minimum size of a DATA record header (12-byte record header + 16-byte DATA fields).
CAPS_DATA_RECORD_SIZE: Final = 28
CAPS_DATA_BODY_STRUCT: Final = struct.Struct('>IIII')

#: Platform ID for Atari ST in CAPS INFO records.
CAPS_PLATFORM_ATARI_ST: Final = 2

#: Encoder type names in CAPS INFO records.
CAPS_ENCODERS: Final = frozendict({
    1: 'CAPS',
    2: 'SPS',
})


@dataclass(kw_only=True, frozen=True, slots=True)
class CAPSInfo:
    '''Parsed metadata from a CAPS container's records.'''
    media_type: int
    encoder_type: int
    encoder_revision: int
    release: int
    revision: int
    min_cylinder: int
    max_cylinder: int
    min_head: int
    max_head: int
    platforms: tuple[int, ...]
    disk_number: int
    image_count: int
    track_count: int
    data_count: int


def caps_record_crc(record: bytes) -> int:
    '''Compute the CAPS record CRC-32 with bytes 8..11 zeroed.'''
    return zlib.crc32(record[:8] + b'\x00\x00\x00\x00' + record[12:]) & 0xffff_ffff


def parse_caps_container(source: ROBinary) -> CAPSInfo:
    '''Validate and parse a CAPS container stream (IPF or CTRaw).

       Verifies the leading CAPS record, every record header length and CRC-32,
       every DATA record's extra payload CRC-32, and the INFO record.'''
    with stream_lock(source):
        total = file_size(source)
        if total < CAPS_RECORD_HEADER_SIZE:
            raise ValueError('Truncated CAPS container')
        source.seek(0)
        first = source.read(CAPS_RECORD_HEADER_SIZE)
        if first != CAPS_MAGIC_RECORD:
            raise ValueError('Invalid CAPS signature record')

        pos = CAPS_RECORD_HEADER_SIZE
        info_fields: tuple[int, ...] | None = None
        image_count = 0
        track_count = 0
        data_count = 0

        while pos < total:
            if pos + CAPS_RECORD_HEADER_SIZE > total:
                raise ValueError('Truncated CAPS record header')
            source.seek(pos)
            rhdr = source.read(CAPS_RECORD_HEADER_SIZE)
            rec_id, rec_len, rec_crc = CAPS_RECORD_HEADER_STRUCT.unpack(rhdr)
            if rec_len < CAPS_RECORD_HEADER_SIZE or pos + rec_len > total:
                raise ValueError(f'Invalid CAPS record length {rec_len}')
            source.seek(pos)
            rec_bytes = source.read(rec_len)
            if caps_record_crc(rec_bytes) != rec_crc:
                raise ValueError(f'CAPS record CRC mismatch for {rec_id!r}')
            pos += rec_len

            if rec_id == b'INFO':
                if rec_len != CAPS_INFO_RECORD_SIZE:
                    raise ValueError(f'Invalid CAPS INFO record size {rec_len}')
                info_fields = CAPS_INFO_BODY_STRUCT.unpack_from(rec_bytes, CAPS_RECORD_HEADER_SIZE)
            elif rec_id == b'IMGE':
                image_count += 1
            elif rec_id == b'TRCK':
                track_count += 1
            elif rec_id == b'DATA':
                if rec_len < CAPS_DATA_RECORD_SIZE:
                    raise ValueError(f'Invalid CAPS DATA record size {rec_len}')
                extra_size, _bit_size, data_crc, _data_key = CAPS_DATA_BODY_STRUCT.unpack_from(rec_bytes, CAPS_RECORD_HEADER_SIZE)
                if pos + extra_size > total:
                    raise ValueError('Truncated CAPS DATA payload')
                if extra_size > 0:
                    payload = source.read(extra_size)
                    if (zlib.crc32(payload) & 0xffff_ffff) != data_crc:
                        raise ValueError('CAPS DATA payload CRC mismatch')
                    pos += extra_size
                data_count += 1

    if info_fields is None:
        raise ValueError('CAPS container is missing an INFO record')
    media_type, encoder_type, encoder_rev, release, revision, _origin = info_fields[0:6]
    min_cyl, max_cyl, min_head, max_head, _cdate, _ctime = info_fields[6:12]
    platforms = tuple(p for p in info_fields[12:16] if p != 0)
    disk_number = info_fields[16]
    if media_type != 1 or min_cyl > max_cyl or min_head > max_head:
        raise ValueError('Invalid CAPS INFO geometry or media type')
    return CAPSInfo(
        media_type=media_type,
        encoder_type=encoder_type,
        encoder_revision=encoder_rev,
        release=release,
        revision=revision,
        min_cylinder=min_cyl,
        max_cylinder=max_cyl,
        min_head=min_head,
        max_head=max_head,
        platforms=platforms,
        disk_number=disk_number,
        image_count=image_count,
        track_count=track_count,
        data_count=data_count,
    )
