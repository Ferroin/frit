# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Decode the lossless A/V Huffman hunks used by MAME laserdisc CHDs.

   The compressed header describes one frame, followed by frame metadata,
   mono audio streams, and delta/RLE-coded YUY2 video. The decoded frame
   has a `chav` header and is zero-padded to the CHD hunk size.
'''

from itertools import accumulate
from struct import pack, unpack_from
from typing import TYPE_CHECKING

lazy from ._bitstream import BitReader, HuffmanDecoder
lazy from ._flac import decode_mono

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Self


def _read_tree(bits: BitReader, alphabet: int) -> HuffmanDecoder:
    tree = HuffmanDecoder(alphabet, 16)
    tree.import_tree_rle(bits)
    bits.align()
    return tree


def _decode_audio(data: bytes, sizes: tuple[int, ...], samples: int, tree_size: int) -> bytes:
    if tree_size == 0xffff:
        end = 0
        pcm = bytearray()
        for size in sizes:
            pcm.extend(decode_mono(data[end:end + size], samples))
            end += size
        return bytes(pcm)

    cursor = tree_size
    if tree_size:
        trees = BitReader(data[:tree_size])
        high = _read_tree(trees, 256)
        low = _read_tree(trees, 256)
        if trees.byte_position != tree_size:
            raise ValueError('Invalid A/V Huffman audio trees')

    pcm = bytearray()
    deltas: Sequence[int]
    for size in sizes:
        stream = data[cursor:cursor + size]
        cursor += size
        if tree_size:
            bits = BitReader(stream)
            deltas = [(high.decode(bits) << 8) | low.decode(bits) for _ in range(samples)]
            if bits.overflowed:
                raise ValueError('Truncated A/V Huffman audio stream')
        else:
            if size != 2 * samples:
                raise ValueError('Invalid A/V Huffman PCM stream size')
            deltas = unpack_from(f'>{samples}H', stream)
        pcm.extend(pack(f'>{samples}H', *(value & 0xffff for value in accumulate(deltas))))
    return bytes(pcm)


class _VideoComponent:
    '''Track the previous sample and the remainder of its run in a scanline.'''
    __slots__ = ('tree', 'value', 'remaining')

    def __init__(self: Self, bits: BitReader) -> None:
        self.tree = _read_tree(bits, 272)
        self.value = self.remaining = 0

    def read(self: Self, bits: BitReader) -> int:
        if self.remaining:
            self.remaining -= 1
        else:
            code = self.tree.decode(bits)
            if code < 0x100:
                self.value = (self.value + code) & 0xff
            elif code < 0x108:
                self.remaining = code - 0x100 + 7
            else:
                self.remaining = (16 << (code - 0x108)) - 1
        return self.value


def _decode_video(data: bytes, width: int, height: int) -> bytes:
    if not data or not data[0] & 0x80:
        raise ValueError('Invalid A/V Huffman lossless video header')
    bits = BitReader(data, 1)
    y, cb, cr = (_VideoComponent(bits) for _ in range(3))
    video = bytearray(2 * width * height)
    offset = 0
    for _ in range(height):
        for _ in range(width // 2):
            video[offset] = y.read(bits)
            video[offset + 1] = cb.read(bits)
            video[offset + 2] = y.read(bits)
            video[offset + 3] = cr.read(bits)
            offset += 4
        y.remaining = cb.remaining = cr.remaining = 0
    if bits.byte_position != len(data):
        raise ValueError('Invalid A/V Huffman video stream size')
    return bytes(video)


def decode_avhuff(data: bytes, length: int) -> bytes:
    '''Return the decoded frame padded to exactly the CHD hunk size.'''
    if len(data) < 10:
        raise ValueError('Truncated A/V Huffman header')
    metadata_size, channels, samples, width, height, tree_size = unpack_from('>BBHHHH', data)
    if channels > 16 or width % 2 or (not width) != (not height):
        raise ValueError('Invalid A/V Huffman frame dimensions')
    frame_size = 12 + metadata_size + 2 * (channels * samples + width * height)
    metadata_offset = 10 + 2 * channels
    audio_offset = metadata_offset + metadata_size
    if frame_size > length or audio_offset > len(data):
        raise ValueError('A/V Huffman frame exceeds hunk size')
    sizes = unpack_from(f'>{channels}H', data, 10)
    video_offset = audio_offset + (0 if tree_size == 0xffff else tree_size) + sum(sizes)
    if video_offset > len(data) or (not channels and tree_size):
        raise ValueError('Invalid A/V Huffman audio stream size')

    audio = _decode_audio(data[audio_offset:video_offset], sizes, samples, tree_size)
    video = _decode_video(data[video_offset:], width, height) if width else b''
    return b'chav' + data[:8] + data[metadata_offset:audio_offset] + audio + video + bytes(length - frame_size)
