# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the shared CAPS / SPS container parser.'''

from io import BytesIO
lazy import zlib

import pytest

from frit.core.formats._helpers.caps import (
    CAPS_DATA_BODY_STRUCT,
    CAPS_INFO_BODY_STRUCT,
    CAPS_MAGIC_RECORD,
    CAPS_PLATFORM_ATARI_ST,
    CAPS_RECORD_HEADER_STRUCT,
    caps_record_crc,
    parse_caps_container,
)


def _caps_record(rec_id: bytes, body: bytes) -> bytes:
    '''Build a CAPS record with a valid CRC-32.'''
    raw = CAPS_RECORD_HEADER_STRUCT.pack(rec_id, 12 + len(body), 0) + body
    crc = caps_record_crc(raw)
    return CAPS_RECORD_HEADER_STRUCT.pack(rec_id, 12 + len(body), crc) + body


def _info_record(
    *,
    media_type: int = 1,
    encoder_type: int = 2,
    encoder_rev: int = 1,
    min_cyl: int = 0,
    max_cyl: int = 79,
    min_head: int = 0,
    max_head: int = 1,
    platforms: tuple[int, int, int, int] = (CAPS_PLATFORM_ATARI_ST, 0, 0, 0),
) -> bytes:
    body = CAPS_INFO_BODY_STRUCT.pack(
        media_type, encoder_type, encoder_rev, 1234, 1, 0,
        min_cyl, max_cyl, min_head, max_head, 20260101, 120000000,
        *platforms, 1, 0, 0, 0, 0,
    )
    return _caps_record(b'INFO', body)


def _data_record(payload: bytes, *, key: int = 0) -> bytes:
    crc = (zlib.crc32(payload) & 0xffff_ffff) if payload else 0
    body = CAPS_DATA_BODY_STRUCT.pack(len(payload), len(payload) * 8, crc, key)
    return _caps_record(b'DATA', body) + payload


def test_parse_caps_valid_ipf_and_ctraw() -> None:
    '''Valid IPF (IMGE+DATA) and CTRaw (TRCK+DATA) containers parse accurately.'''
    ipf = CAPS_MAGIC_RECORD + _info_record() + _caps_record(b'IMGE', b'\x00' * 68) + _data_record(b'PAYLOAD') + _data_record(b'')
    info = parse_caps_container(BytesIO(ipf))
    assert info.platforms == (CAPS_PLATFORM_ATARI_ST,)
    assert info.image_count == 1
    assert info.track_count == 0
    assert info.data_count == 2
    assert info.release == 1234

    ctr = CAPS_MAGIC_RECORD + _info_record() + _caps_record(b'CTEI', b'\x00' * 16) + _caps_record(b'TRCK', b'\x00' * 16) + _data_record(b'RAW')
    cinfo = parse_caps_container(BytesIO(ctr))
    assert cinfo.track_count == 1
    assert cinfo.data_count == 1


@pytest.mark.parametrize(('blob', 'match'), (
    (b'CAP', 'Truncated CAPS container'),
    (b'BAD!' + b'\x00' * 8, 'Invalid CAPS signature'),
    (CAPS_MAGIC_RECORD + b'INFO', 'Truncated CAPS record header'),
    (CAPS_MAGIC_RECORD + CAPS_RECORD_HEADER_STRUCT.pack(b'INFO', 4, 0), 'Invalid CAPS record length'),
    (CAPS_MAGIC_RECORD + CAPS_RECORD_HEADER_STRUCT.pack(b'INFO', 96, 0) + b'\x00' * 84, 'CRC mismatch'),
    (CAPS_MAGIC_RECORD + _caps_record(b'INFO', b'\x00' * 4), 'Invalid CAPS INFO record size'),
    (CAPS_MAGIC_RECORD + _caps_record(b'DATA', b'\x00' * 4), 'Invalid CAPS DATA record size'),
    (CAPS_MAGIC_RECORD + _info_record() + _caps_record(b'DATA', CAPS_DATA_BODY_STRUCT.pack(10, 80, 0, 0)), 'Truncated CAPS DATA payload'),
    (CAPS_MAGIC_RECORD + _info_record() + _caps_record(b'DATA', CAPS_DATA_BODY_STRUCT.pack(4, 32, 0, 0)) + b'ABCD', 'DATA payload CRC mismatch'),
    (CAPS_MAGIC_RECORD + _caps_record(b'IMGE', b'\x00' * 4), 'missing an INFO record'),
    (CAPS_MAGIC_RECORD + _info_record(media_type=2), 'Invalid CAPS INFO geometry'),
))
def test_parse_caps_rejects_invalid(blob: bytes, match: str) -> None:
    '''Malformed CAPS containers raise ValueError.'''
    with pytest.raises(ValueError, match=match):
        parse_caps_container(BytesIO(blob))
