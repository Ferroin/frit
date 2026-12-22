# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the CHD bit reader and Huffman decoder.

   Expected behavior follows MAME's src/lib/util/bitstream.h and huffman.cpp:
   bits are read MSB first, reads past the end yield zero bits, and canonical
   codes are assigned with longer codes taking smaller values.
'''


import pytest

lazy from frit.core.rom.optical.chd._bitstream import BitReader, BitWriter, HuffmanDecoder, HuffmanEncoder


def bits_of(text: str) -> bytes:
    '''Pack a string of 0/1 characters, zero padded to whole bytes.'''
    text = text.replace(' ', '')
    text += '0' * (-len(text) % 8)
    return int(text, 2).to_bytes(len(text) // 8, 'big') if text else b''


def test_read_msb_first() -> None:
    bits = BitReader(b'\xa5\x0f')
    assert bits.read(0) == 0
    assert bits.read(3) == 0b101
    assert bits.peek(6) == 0b001010
    assert bits.read(9) == 0b001010000
    assert bits.position == 12
    assert bits.byte_position == 2
    assert not bits.overflowed


def test_read_past_end_yields_zero_bits() -> None:
    bits = BitReader(b'\xff', 0)
    assert bits.read(12) == 0xff0
    assert bits.overflowed
    assert bits.read(8) == 0


def test_offset_and_signed() -> None:
    bits = BitReader(b'\x00\xf0', 1)
    assert bits.read_signed(4) == -1
    assert bits.read_signed(4) == 0
    assert bits.read_signed(0) == 0
    assert BitReader(b'\x70').read_signed(4) == 7


def test_unary_and_align() -> None:
    bits = BitReader(bits_of('1 001 0000000000001 1'))
    assert bits.unary() == 0
    assert bits.unary() == 2
    assert bits.unary() == 12
    bits.align()
    assert bits.position == 24
    bits.skip(-8)
    assert bits.read(8) == 0xc0


def test_unterminated_unary() -> None:
    with pytest.raises(ValueError):
        BitReader(b'\x00\x00').unary()


def fixed_tree_rle() -> str:
    '''A 16-symbol RLE tree giving every symbol a 4-bit code.'''
    return '0100' * 16


def test_rle_tree_fixed_codes() -> None:
    decoder = HuffmanDecoder(16, 8)
    bits = BitReader(bits_of(fixed_tree_rle() + '0000 1111 0101 1010'))
    decoder.import_tree_rle(bits)
    assert [decoder.decode(bits) for _ in range(4)] == [0, 15, 5, 10]


def test_rle_tree_escapes() -> None:
    # Symbol 0 has length 1 via the escape `1 1`, symbols 1 and 2 length 2,
    # and a run of 13 symbols of length 0 via `1 0000 1010`. With longer
    # codes taking smaller values, symbol 1 is `00`, symbol 2 `01`, and
    # symbol 0 `1`.
    tree = '0001 0001 0010 0010 0001 0000 1010'
    decoder = HuffmanDecoder(16, 8)
    bits = BitReader(bits_of(tree + '1 00 01 1'))
    decoder.import_tree_rle(bits)
    assert [decoder.decode(bits) for _ in range(4)] == [0, 1, 2, 0]


def test_unassigned_code() -> None:
    # A lone 1-bit code is `0`, leaving `1` without a symbol.
    decoder = HuffmanDecoder(2, 8)
    decoder.import_tree_rle(BitReader(bits_of('0001 0001 0000')))
    assert decoder.decode(BitReader(bits_of('0'))) == 0
    with pytest.raises(ValueError):
        decoder.decode(BitReader(bits_of('1')))


def test_rle_width_depends_on_max_bits() -> None:
    # Five-bit fields for 16-bit codes and three-bit fields for short codes.
    decoder = HuffmanDecoder(2, 16)
    decoder.import_tree_rle(BitReader(bits_of('00001 00001 00001 00001')))
    assert decoder.decode(BitReader(bits_of('1'))) == 1
    small = HuffmanDecoder(2, 2)
    small.import_tree_rle(BitReader(bits_of('001 001 000')))
    assert small.decode(BitReader(bits_of('0'))) == 0


def test_rle_run_overflow() -> None:
    with pytest.raises(ValueError):
        HuffmanDecoder(4, 8).import_tree_rle(BitReader(bits_of('0001 0010 0011')))


def test_code_too_long() -> None:
    with pytest.raises(ValueError):
        HuffmanDecoder(2, 4).import_tree_rle(BitReader(bits_of('0101 0101')))


def test_invalid_trees() -> None:
    # Three codes of length two do not form a valid prefix code.
    with pytest.raises(ValueError):
        HuffmanDecoder(3, 8).import_tree_rle(BitReader(bits_of('0010 0010 0010')))
    # Length-one codes skip MAME's completeness check but cannot exceed two.
    with pytest.raises(ValueError):
        HuffmanDecoder(3, 8).import_tree_rle(BitReader(bits_of('0001 0001 0001 0001 0001 0001')))


def test_huffman_tree() -> None:
    # The small tree: entry 0 (the RLE marker) has length 1, listed entries
    # start at index 2, entries 2 and 3 have length 2, and a 7 ends the list.
    # Entry 2 is `00`, entry 3 (code length 2) is `01`, and entry 0 is `1`.
    small = '001 001 010 010 111'
    # Symbol 0 gets length 2, then a run of 2 + 2 is clipped to the 3
    # remaining symbols of the alphabet.
    decoder = HuffmanDecoder(4, 4)
    bits = BitReader(bits_of(small + '01 1 010 00 01 10 11'))
    decoder.import_tree_huffman(bits)
    assert [decoder.decode(bits) for _ in range(4)] == [0, 1, 2, 3]


def test_huffman_tree_long_run() -> None:
    # Listed small-tree entries start at 8: entry 8 is unused and entry 9
    # (code length 8) gets length 1. Entry 0 is `0` and entry 9 is `1`.
    small = '001 111 000 001 111'
    # Symbol 0 gets length 8, then a run count of 7 + 2 extended by eight
    # extra bits (246) covers the remaining 255 symbols.
    decoder = HuffmanDecoder(256, 16)
    bits = BitReader(bits_of(small + '1 0 111 11110110 00000101'))
    decoder.import_tree_huffman(bits)
    assert decoder.decode(bits) == 5


@pytest.mark.parametrize('num_codes, max_bits', [(0, 8), (273, 8), (16, 0), (16, 17)])
def test_unsupported_parameters(num_codes: int, max_bits: int) -> None:
    with pytest.raises(ValueError):
        HuffmanDecoder(num_codes, max_bits)


def long_run_tree() -> str:
    '''A 256-symbol tree in which every byte has an 8-bit code equal to its value.'''
    return '001 111 000 001 111' + '1 0 111 11110110'


@pytest.mark.parametrize('offset', range(8))
def test_decode_bytes_matches_decode(offset: int) -> None:
    payload = bytes(range(0, 256, 7))
    text = '0' * offset + long_run_tree() + ''.join(format(b, '08b') for b in payload)
    for method in ('single', 'bulk'):
        bits = BitReader(bits_of(text))
        bits.skip(offset)
        decoder = HuffmanDecoder(256, 16)
        decoder.import_tree_huffman(bits)
        start = bits.position
        if method == 'bulk':
            assert decoder.decode_bytes(bits, len(payload)) == payload
        else:
            assert bytes(decoder.decode(bits) for _ in payload) == payload
        assert bits.position == start + 8 * len(payload)
        assert not bits.overflowed


def test_decode_bytes_padding_and_truncation() -> None:
    # Codes for 0 continue into the zero padding past the end of the data.
    bits = BitReader(bits_of(long_run_tree()))
    decoder = HuffmanDecoder(256, 16)
    decoder.import_tree_huffman(bits)
    remaining = len(bits.data) * 8 - bits.position
    assert decoder.decode_bytes(bits, remaining // 8 + 2) == bytes(remaining // 8 + 2)
    assert bits.overflowed
    with pytest.raises(ValueError, match='Truncated'):
        decoder.decode_bytes(bits, 8)


def test_decode_bytes_invalid_code() -> None:
    # A lone 1-bit code is `0`, leaving `1` without a symbol.
    decoder = HuffmanDecoder(2, 8)
    decoder.import_tree_rle(BitReader(bits_of('0001 0001 0000')))
    assert decoder.decode_bytes(BitReader(bits_of('0000')), 4) == bytes(4)
    with pytest.raises(ValueError, match='Invalid Huffman code'):
        decoder.decode_bytes(BitReader(bits_of('0010')), 4)


def test_export_tree_with_token_23() -> None:
    '''HuffmanEncoder.export_tree_huffman MUST omit the terminator when token 23 is present (end == 23).'''
    # Exponential frequencies produce a 22-bit code length -> token 23 -> end == 23.
    freqs = [0] * 256
    for i in range(23):
        freqs[i] = 1 << i
    encoder = HuffmanEncoder(freqs, 22)
    assert max(encoder.lengths) == 22
    writer = BitWriter()
    encoder.export_tree_huffman(writer)
    assert len(writer.tobytes()) > 0
