# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CHD hunk codecs.

   Codec formats follow MAME's src/lib/util/chdcodec.cpp: raw Deflate, LZMA
   without an end marker using fixed properties, single Zstandard frames, and
   CD hunks made of an ECC bitmap, a big-endian length of the compressed
   sector data (two bytes for hunks under 64 KiB, three otherwise), the
   compressed sector data, and the compressed subcode. Codecs are exercised
   end to end against chdman output by the CD and DVD view tests.
'''

from compression import zstd
from typing import TYPE_CHECKING
lazy import lzma
lazy import struct
lazy import zlib

import pytest

from frit.core.rom.optical.chd.codec import (
    CD_FRAME_SIZE,
    CD_SECTOR_SIZE,
    CODECS,
    CDLZMACodec,
    CDZlibCodec,
    FLACCodec,
    HuffmanCodec,
    LZMACodec,
    ZlibCodec,
    ZstdCodec,
    _lzma_dictionary_size,
    get_codec,
)
lazy from frit.core.rom.optical.chd._bitstream import BitWriter
lazy from frit.core.rom.optical.chd.ecc import SYNC, regenerate
lazy from frit.core.rom.optical.chd.file import CHDFile

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import BinaryIO, Final


def deflate(data: bytes) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    return compressor.compress(data) + compressor.flush()


def lzma_raw(data: bytes) -> bytes:
    return lzma.compress(data, format=lzma.FORMAT_RAW, filters=({'id': lzma.FILTER_LZMA1, 'dict_size': 1 << 16, 'lc': 3, 'lp': 0, 'pb': 2},))


PAYLOAD: Final = bytes(range(256)) * 16


def test_get_codec() -> None:
    assert set(CODECS) == {'zlib', 'zstd', 'lzma', 'huff', 'flac', 'cdzl', 'cdzs', 'cdlz', 'cdfl', 'avhu'}
    codec = get_codec('cdlz', CD_FRAME_SIZE * 8)
    assert isinstance(codec, CDLZMACodec)
    assert codec.name == 'CD LZMA'
    with pytest.raises(NotImplementedError):
        get_codec('avhu', 0x1000).compress(PAYLOAD)
    with pytest.raises(ValueError):
        get_codec('nope', 0x1000)


@pytest.mark.parametrize('huffman', (False, True))
def test_avhuff_legacy_audio(huffman: bool) -> None:
    '''Raw and Huffman-coded audio streams both contain 16-bit deltas.'''
    trees = b''
    if huffman:
        # A canonical tree with all 256 symbols at length eight encodes each
        # symbol as itself. Lengths are RLE encoded in five-bit fields.
        bits = BitWriter()
        for count in (34,) * 7 + (18,):
            bits.write(1, 5)
            bits.write(8, 5)
            bits.write(count - 3, 5)
        trees = bits.tobytes() * 2
    deltas = b'\x7f\xff\x00\x03\xff\xff'
    header = struct.pack('>BBHHH', 1, 1, 3, 0, 0)
    compressed = header + struct.pack('>HH', len(trees), len(deltas)) + b'M' + trees + deltas
    codec = get_codec('avhu', 32)
    assert codec.decompress(compressed, 32) == b'chav' + header + b'M\x7f\xff\x80\x02\x80\x01' + bytes(13)
    with pytest.raises(ValueError, match='audio stream'):
        codec.decompress(compressed[:-1], 32)


    short_channel = struct.pack('>HH', len(trees), len(deltas) - 1) + b'M' + trees + deltas[:-1]
    message = 'Truncated A/V Huffman audio stream' if huffman else 'Invalid A/V Huffman PCM stream size'
    with pytest.raises(ValueError, match=message):
        codec.decompress(header + short_channel, 32)

    if huffman:
        padded_tree = struct.pack('>HH', len(trees) + 1, len(deltas)) + b'M' + trees + b'\0' + deltas
        with pytest.raises(ValueError, match='Invalid A/V Huffman audio trees'):
            codec.decompress(header + padded_tree, 32)


def test_avhuff_rejects_short_header() -> None:
    with pytest.raises(ValueError, match='Truncated A/V Huffman header'):
        get_codec('avhu', 32).decompress(bytes(9), 32)


@pytest.mark.parametrize('metadata, channels, width, height, message', (
    pytest.param(0, 17, 0, 0, 'frame dimensions', id='channel-count'),
    pytest.param(0, 0, 3, 1, 'frame dimensions', id='odd-width'),
    pytest.param(0, 0, 2, 0, 'frame dimensions', id='missing-height'),
    pytest.param(0, 0, 4, 4, 'exceeds hunk size', id='frame-too-large'),
    pytest.param(2, 0, 0, 0, 'exceeds hunk size', id='short-metadata'),
    pytest.param(0, 0, 2, 1, 'lossless video header', id='lossless-flag'),
))
def test_avhuff_rejects_invalid_frame(metadata: int, channels: int, width: int, height: int, message: str) -> None:
    header = struct.pack('>BBHHHH', metadata, channels, 0, width, height, 0)
    with pytest.raises(ValueError, match=message):
        get_codec('avhu', 32).decompress(header + b'\0', 32)


def test_avhuff_rejects_trailing_video_data(chd_fixture: Callable[[str], BinaryIO]) -> None:
    source = chd_fixture('laserdisc')
    chd = CHDFile(source)
    entry = chd.hunk_map[0]
    source.seek(entry.offset)
    codec = get_codec('avhu', chd.header.hunk_bytes)
    encoded = source.read(entry.length)
    assert codec.decompress(encoded, chd.header.hunk_bytes) == chd.read_hunk(0)
    with pytest.raises(ValueError, match='Invalid A/V Huffman video stream size'):
        codec.decompress(encoded + b'\0', chd.header.hunk_bytes)

@pytest.mark.parametrize('codec, compressed', [
    (ZlibCodec, deflate(PAYLOAD)),
    (ZstdCodec, zstd.compress(PAYLOAD)),
    (LZMACodec, lzma_raw(PAYLOAD)),
])
def test_generic_codecs(codec: type[ZlibCodec | ZstdCodec | LZMACodec], compressed: bytes) -> None:
    instance = codec(len(PAYLOAD))
    assert instance.decompress(compressed, len(PAYLOAD)) == PAYLOAD
    with pytest.raises(ValueError):
        instance.decompress(compressed, len(PAYLOAD) + 1)
    with pytest.raises(ValueError):
        instance.decompress(b'\xff' * 32, len(PAYLOAD))


def test_lzma_dictionary_size() -> None:
    # The LZMA SDK picks the smallest 2 << n or 3 << n (n >= 11) holding the hunk.
    assert _lzma_dictionary_size(0x1000) == 0x1000
    assert _lzma_dictionary_size(0x1001) == 0x1800
    assert _lzma_dictionary_size(19584) == 0x6000
    assert _lzma_dictionary_size(1 << 32) == 1 << 26


def test_huffman() -> None:
    # A tree giving every byte an 8-bit code equal to its value: the small
    # tree maps code `1` to code length 8, and an extended run covers bytes 1-255.
    tree = '001111000001111' + '10111' + '11110110'
    bits = tree + ''.join(format(b, '08b') for b in b'CHD!')
    bits += '0' * (-len(bits) % 8)
    data = int(bits, 2).to_bytes(len(bits) // 8, 'big')
    assert HuffmanCodec(4).decompress(data, 4) == b'CHD!'
    # One symbol past the data reads into the zero padding; more runs out entirely.
    for length in (5, 8):
        with pytest.raises(ValueError, match='Truncated'):
            HuffmanCodec(length).decompress(data, length)


@pytest.mark.parametrize('data, length', [(b'', 4), (b'L', 6), (b'X\0\0', 4)])
def test_flac_invalid(data: bytes, length: int) -> None:
    with pytest.raises(ValueError):
        FLACCodec(length).decompress(data, length)


def cd_hunk(frames: int, flagged: set[int]) -> tuple[bytes, bytes]:
    '''Build a cdzl hunk; flagged frames have their sync and parity stripped.'''
    sectors = bytearray()
    subcode = bytearray()
    plain = bytearray()
    for frame in range(frames):
        sector = bytearray(CD_SECTOR_SIZE)
        sector[12:16] = bytes((0, 2, frame, 1))
        sector[16:2064] = bytes([frame + 1]) * 2048
        regenerate(sector)
        plain += sector + bytes([frame]) * 96
        if frame in flagged:
            sector[0:12] = bytes(12)
            sector[0x81c:0x930] = bytes(0x114)
        sectors += sector
        subcode += bytes([frame]) * 96
    bitmap = bytearray((frames + 7) // 8)
    for frame in flagged:
        bitmap[frame // 8] |= 1 << (frame % 8)
    base = deflate(bytes(sectors))
    width = 2 if frames * CD_FRAME_SIZE < 0x10000 else 3
    return bytes(bitmap) + len(base).to_bytes(width, 'big') + base + deflate(bytes(subcode)), bytes(plain)


@pytest.mark.parametrize('frames', [8, 27])
def test_cd_codec(frames: int) -> None:
    data, plain = cd_hunk(frames, {0, 2, frames - 1})
    assert plain[:12] == SYNC
    assert CDZlibCodec(frames * CD_FRAME_SIZE).decompress(data, frames * CD_FRAME_SIZE) == plain


def test_cd_codec_errors() -> None:
    with pytest.raises(ValueError):
        CDZlibCodec(1000)
    codec = CDZlibCodec(CD_FRAME_SIZE)
    with pytest.raises(ValueError, match='frames'):
        codec.decompress(b'', 1000)
    with pytest.raises(ValueError, match='Truncated'):
        codec.decompress(b'\0\0', CD_FRAME_SIZE)
    with pytest.raises(ValueError, match='Truncated'):
        codec.decompress(b'\0\0\x10', CD_FRAME_SIZE)


def test_flac_codec_compress_rejects_partial_samples() -> None:
    with pytest.raises(ValueError, match='Invalid CHD FLAC hunk'):
        get_codec('flac', 4096).compress(b'\0' * 6)


def test_cd_codec_partial() -> None:
    '''Partial decompression restores the sync pattern of flagged sectors, but leaves their parity zeroed.'''
    frames = 8
    flagged = {0, 2, 7}
    data, plain = cd_hunk(frames, flagged)
    codec = CDZlibCodec(frames * CD_FRAME_SIZE)
    result, complete = codec.decompress_partial(data, frames * CD_FRAME_SIZE)
    expected = bytearray(plain)

    for frame in flagged:
        expected[frame * CD_FRAME_SIZE + 0x81c:frame * CD_FRAME_SIZE + 0x930] = bytes(0x114)

    assert not complete
    assert result == expected

    data, plain = cd_hunk(frames, set())
    assert codec.decompress_partial(data, frames * CD_FRAME_SIZE) == (plain, True)


def test_partial_default() -> None:
    '''Codecs without redundant data always decompress completely.'''
    data = bytes(range(256)) * 4
    assert ZlibCodec(len(data)).decompress_partial(deflate(data), len(data)) == (data, True)
