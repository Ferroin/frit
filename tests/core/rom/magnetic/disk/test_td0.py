# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for shared Sydex TeleDisk (TD0) helpers.'''

import struct

from io import BytesIO
from random import Random
from struct import pack

import pytest

from frit.core.rom.header.exceptions import BadHeader
from frit.core.rom.magnetic.disk import td0
from frit.core.rom.magnetic.disk.td0 import (
    TD0Disk,
    TD0Header,
    TD0Sector,
    TD0Track,
    compress_td0,
    decode_td0_sector,
    encode_td0_disk,
    open_td0,
    read_td0_sectors,
    td0_crc,
    td0_info,
)
from frit.core.types.file import ROFileBase


def _td0_header(
    *,
    sig: bytes = b'TD',
    volume: int = 0,
    version: int = 21,
    rate: int = 0,
    drive: int = 3,
    stepping: int = 0,
    sides: int = 1,
    bad_crc: bool = False,
) -> bytes:
    body = struct.pack('<2sBBBBBBBB', sig, volume, 0, version, rate, drive, stepping, 0, sides)
    crc = td0_crc(body) ^ (1 if bad_crc else 0)
    return body + struct.pack('<H', crc)


def _td0_sector_record(cyl: int, head: int, sec_id: int, size_code: int, encoding: int, payload: bytes, flags: int = 0) -> bytes:
    header = bytes((cyl, head, sec_id, size_code, flags, 0))
    if size_code > 6 or flags & 0x30:
        return header
    block = bytes((encoding,)) + payload
    return header + struct.pack('<H', len(block)) + block


def test_decode_td0_sector_all_methods() -> None:
    raw = bytes(range(128))
    assert decode_td0_sector(0, raw, 128) == raw
    assert decode_td0_sector(1, struct.pack('<H', 64) + b'AB', 128) == b'AB' * 64
    rle = bytes((0, 4)) + b'TEST' + bytes((2, 31)) + b'WXYZ'
    assert decode_td0_sector(2, rle, 128) == b'TEST' + b'WXYZ' * 31

    with pytest.raises(ValueError, match='repeated-pattern'):
        decode_td0_sector(1, b'\x01\x00', 128)
    with pytest.raises(ValueError, match='Truncated'):
        decode_td0_sector(2, b'\x00', 128)
    with pytest.raises(ValueError, match='sector run'):
        decode_td0_sector(2, bytes((0, 10)) + b'short', 128)
    with pytest.raises(ValueError, match='Unsupported'):
        decode_td0_sector(3, raw, 128)
    with pytest.raises(ValueError, match='Wrong'):
        decode_td0_sector(0, b'short', 128)


def test_td0_header_and_read_sectors_with_comment() -> None:
    comment_text = b'Test disk\x00line2\x00'
    comment_hdr = struct.pack('<HH6B', 0, len(comment_text), 0, 0, 0, 0, 0, 0)
    sec0 = _td0_sector_record(0, 0, 1, 0, 1, struct.pack('<H', 64) + b'\xaa\x55')
    sec_missing = _td0_sector_record(0, 0, 2, 0, 0, b'', flags=0x20)
    track = bytes((2, 0, 0, 0)) + sec0 + sec_missing + b'\xff'
    data = _td0_header(stepping=0x80, sides=2) + comment_hdr + comment_text + track

    stream = BytesIO(data)
    header = TD0Header(stream)
    assert header.version == '2.1'
    assert header.volume == 0
    assert header.data_rate_code == 0
    assert header.drive_type == 3
    assert header.sides == 2
    assert header.advanced_compression is False
    assert header.comment == 'Test disk\nline2'
    assert header.info['data'] == {
        'Version': {'value': '2.1'},
        'Sides': {'value': 2},
        'Advanced Compression': {'value': False},
    }

    sectors = read_td0_sectors(stream)
    assert sectors is not None
    assert sectors[(0, 0)][1] == b'\xaa\x55' * 64
    assert 2 not in sectors[(0, 0)]


def test_td0_header_advanced_compression_and_errors() -> None:
    adv = _td0_header(sig=b'td') + b'\x01\x02\x03'
    header = TD0Header(BytesIO(adv))
    assert header.advanced_compression is True
    assert header.comment is None
    assert read_td0_sectors(BytesIO(adv)) is None

    for bad in (
        _td0_header(bad_crc=True) + b'\xff',
        _td0_header(sides=0) + b'\xff',
        _td0_header(),  # truncated after header
        _td0_header(stepping=0x80) + b'\x00\x00',  # truncated comment header
        _td0_header(stepping=0x80) + struct.pack('<HH6B', 0, 50, 0, 0, 0, 0, 0, 0) + b'short',  # truncated comment body
    ):
        with pytest.raises(BadHeader):
            TD0Header(BytesIO(bad))


@pytest.mark.parametrize(
    'payload',
    [
        b'short',
        _td0_header(volume=1) + b'\xff',
        _td0_header(stepping=0x80) + b'\x00\x00',
        _td0_header(stepping=0x80) + struct.pack('<HH6B', 0, 50, 0, 0, 0, 0, 0, 0) + b'short',
        _td0_header() + b'',
        _td0_header() + b'\x01\x00',  # truncated track header
        _td0_header() + b'\x01\x00\x00\x00\x00\x00',  # truncated sector header
        _td0_header() + b'\x01\x00\x00\x00' + bytes((0, 0, 1, 0, 0, 0)) + b'\x01',  # truncated len
        _td0_header() + b'\x01\x00\x00\x00' + bytes((0, 0, 1, 0, 0, 0)) + struct.pack('<H', 0),  # zero block len
        _td0_header() + b'\x01\x00\x00\x00' + bytes((0, 0, 1, 0, 0, 0)) + struct.pack('<H', 50) + b'\x00short',  # truncated block
        _td0_header() + b'\x01\x00\x00\x00' + _td0_sector_record(0, 0, 1, 0, 3, b'\x00'),  # bad encoding
    ],
)
def test_read_td0_sectors_rejects_malformed(payload: bytes) -> None:
    assert read_td0_sectors(BytesIO(payload)) is None


def test_td0_info_rejects_invalid_header() -> None:
    image = bytes.fromhex('54440000150003000001912c')
    with pytest.raises(ValueError, match='Invalid TeleDisk header'):
        td0_info(BytesIO(image), len(image))


def test_teledisk_comment_and_sector_without_data() -> None:
    # A comment flag in the file header and a no-data flag in the sector header.
    header = bytes.fromhex('54440000150003800001be27')
    comment = b'Label\0Second line\0'
    comment_record = pack('<HH6B', 0, len(comment), 126, 1, 12, 0, 0, 0) + comment
    track = b'\x01\0\0\0' + b'\0\0\x01\0\x20\0'
    image = header + comment_record + track + b'\xff'
    metadata = td0_info(BytesIO(image), len(image))
    assert metadata['comment'] == 'Label\nSecond line'
    assert metadata['tracks'] == metadata['sectors'] == 1
    assert metadata['advanced_compression'] is False


@pytest.mark.parametrize('payload', (b'\0\0', b'\x01\0\x03'))
def test_teledisk_rejects_invalid_sector_encoding(payload: bytes) -> None:
    image = bytes.fromhex('54440000150003000001902c01000000000001000000') + payload + b'\xff'
    with pytest.raises(ValueError, match='Invalid TeleDisk sector encoding'):
        td0_info(BytesIO(image), len(image))


def test_teledisk_advanced_compression_metadata() -> None:
    header = bytes.fromhex('74640000150003000001a84b')
    with pytest.raises(ValueError, match='Empty TeleDisk compressed stream'):
        td0_info(BytesIO(header), len(header))
    # The metadata reader leaves the compressed stream opaque.
    image = header + b'\xaa'
    metadata = td0_info(BytesIO(image), len(image))
    assert metadata['advanced_compression'] is True
    assert 'sectors' not in metadata


def test_missing_teledisk_writer_payload() -> None:
    sector = TD0Sector(cylinder=0, head=0, number=1, size_code=2, flags=0x20, data=None)
    track = TD0Track(cylinder=0, head=0, fm=False, sectors=(sector,))
    disk = TD0Disk(tracks=(track,), sides=1, comment=None, rate=0, drive=1, stepping=0, dos_only=False)
    with pytest.raises(ValueError, match='without data'):
        encode_td0_disk(disk)


def test_empty_huffman_stream() -> None:
    assert bytes(td0._decompress_td0(b'')) == b''


def test_huffman_frequency_rescaling() -> None:
    tree = td0._HuffmanTree()
    for symbol in range(32768):
        expected = symbol % 256
        node = tree.parents[expected + td0._NODES]
        bits = []
        while node != td0._ROOT:
            parent = tree.parents[node]
            bits.append(node - tree.children[parent])
            node = parent
        assert tree.read_symbol(reversed(bits)) == expected
    assert tree.frequencies[td0._ROOT] < 32768


@pytest.mark.parametrize('data', (
    b'', b'a', b'ab' * 700, bytes(20000), bytes(range(256)) * 20, Random(1).randbytes(9000),
    Random(2).randbytes(3900) * 3, Random(3).randbytes(4036) * 2, Random(4).randbytes(4037) * 2,
))
def test_advanced_compression_round_trip(data: bytes) -> None:
    decoded = bytes(td0._decompress_td0(compress_td0(data)))
    assert decoded[:len(data)] == data
    # Up to seven bits of padding may decode as one more symbol, which follows the end marker of an image.
    assert len(decoded) - len(data) <= 60


def test_open_td0() -> None:
    '''Advanced compression MUST read as the same image without it, at any position.'''
    sector = TD0Sector(cylinder=0, head=0, number=1, size_code=2, flags=0, data=bytes(range(256)) * 2)
    disk = TD0Disk(
        tracks=(TD0Track(cylinder=0, head=0, fm=True, sectors=(sector,)),), sides=1, comment=None, rate=0, drive=1, stepping=0, dos_only=False,
    )
    plain = encode_td0_disk(disk)
    assert plain[14] == 0x80
    source = BytesIO(plain)
    assert open_td0(source) is source
    source = BytesIO(encode_td0_disk(disk, advanced=True))
    source.seek(5)
    view = open_td0(source)
    assert isinstance(view, ROFileBase)
    assert source.tell() == 5
    assert view.read(20) == plain[:20]
    assert (view.seek(-10, 1), view.read(30), view.tell()) == (10, plain[10:40], 40)
    end = view.seek(0, 2)
    assert end >= len(plain)
    assert view.read() == b''
    assert view.seek(0) == 0
    assert view.read()[:len(plain)] == plain
    with pytest.raises(ValueError, match='whence'):
        view.seek(0, 3)
    with pytest.raises(ValueError, match='Negative'):
        view.seek(-1)
    assert view.name == 'TeleDisk records'
    states = [view.closed]
    view.close()
    states.append(view.closed)
    assert states == [False, True]
    assert read_td0_sectors(source) == {(0, 0): {1: sector.data}}


def test_open_td0_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match=r'1\.x advanced'):
        open_td0(BytesIO(_td0_header(sig=b'td', version=15) + b'\0'))
    monkeypatch.setattr(td0, 'TD0_MAX_SIZE', 12)
    for sig in (b'TD', b'td'):
        image = BytesIO(_td0_header(sig=sig) + b'\xff')
        with pytest.raises(ValueError, match='container size'):
            open_td0(image)
        assert read_td0_sectors(image) is None
    # Other files are left to the caller to reject, and ordinary images of the maximum size are accepted.
    other = BytesIO(bytes(13))
    assert open_td0(other) is other
    monkeypatch.setattr(td0, 'TD0_MAX_SIZE', 13)
    ordinary = BytesIO(_td0_header() + b'\xff')
    assert open_td0(ordinary) is ordinary


def test_too_many_sectors() -> None:
    sector = TD0Sector(cylinder=0, head=0, number=1, size_code=0, flags=0, data=bytes(128))
    track = TD0Track(cylinder=0, head=0, fm=False, sectors=(sector,) * 255)
    disk = TD0Disk(tracks=(track,), sides=1, comment=None, rate=0, drive=1, stepping=0, dos_only=False)
    with pytest.raises(ValueError, match='Too many sectors'):
        encode_td0_disk(disk)
