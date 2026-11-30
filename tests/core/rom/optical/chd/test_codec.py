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
lazy from frit.core.rom.optical.chd._ecc import SYNC, regenerate

if TYPE_CHECKING:
    from typing import Final


def deflate(data: bytes) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    return compressor.compress(data) + compressor.flush()


def lzma_raw(data: bytes) -> bytes:
    return lzma.compress(data, format=lzma.FORMAT_RAW, filters=({'id': lzma.FILTER_LZMA1, 'dict_size': 1 << 16, 'lc': 3, 'lp': 0, 'pb': 2},))


PAYLOAD: Final = bytes(range(256)) * 16


def test_get_codec() -> None:
    assert set(CODECS) == {'zlib', 'zstd', 'lzma', 'huff', 'flac', 'cdzl', 'cdzs', 'cdlz', 'cdfl'}
    codec = get_codec('cdlz', CD_FRAME_SIZE * 8)
    assert isinstance(codec, CDLZMACodec)
    assert codec.name == 'CD LZMA'
    with pytest.raises(NotImplementedError):
        get_codec('avhu', 0x1000)
    with pytest.raises(ValueError):
        get_codec('nope', 0x1000)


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
