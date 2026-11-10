# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Legacy secondary-codec vectors from xdelta3-djw.h and xdelta3-fgk.h.

https://github.com/jmacd/xdelta/tree/5d936d2c30f78729375c3ae070248a05bef27bd2/xdelta3
These formats are not specified by RFC 3284. Integration tests also use
patches produced independently by the pinned reference encoder.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.patch.exceptions', 'frit.core.file.patch.vcdiff',
    'frit.core.file.patch.vcdiff_secondary', 'io', 'pytest', 'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING, cast

import pytest

from frit.core.file.patch.exceptions import InvalidPatch
from frit.core.file.patch.vcdiff import _Section
from frit.core.file.patch.vcdiff_secondary import FGKDecoder, _Bits, _Huffman, _mtf_values, decompress_djw

if TYPE_CHECKING:
    from typing import Final

    from frit.core.types.file import RWBinaryFile


def bit_bytes(bits: str) -> bytes:
    '''Pack wire-order bits into the low-to-high bit positions of each byte.'''
    return bytes(sum(int(bit) << index for index, bit in enumerate(bits[offset:offset + 8])) for offset in range(0, len(bits), 8))


def bit_reader(bits: str) -> _Bits:
    data = bit_bytes(bits)
    return _Bits(_Section(BytesIO(data), 0, len(data)))


@pytest.mark.parametrize('lengths, message', (
    ((-1,), 'length'), ((21,), 'length'), ((1, 1, 1), 'Oversubscribed'), ((0, 0), 'Empty'),
))
def test_invalid_huffman_tables(lengths: tuple[int, ...], message: str) -> None:
    '''Reject out-of-range, oversubscribed, and empty prefix tables.'''
    with pytest.raises(InvalidPatch, match=message):
        _Huffman(lengths, 20)


def test_incomplete_huffman_code() -> None:
    '''An unused bit pattern in an incomplete table cannot produce a symbol.'''
    with pytest.raises(InvalidPatch, match='Invalid Huffman code'):
        _Huffman((1,), 20).read(bit_reader('1'))


@pytest.mark.parametrize('bits, values, count, skip, message', (
    ('1', [0, 1], 1, 0, 'repetition'),
    ('1', [0], 1, 0, 'move-to-front'),
    ('010', [1, 0], 4, 1, 'repetition'),
))
def test_invalid_mtf(bits: str, values: list[int], count: int, skip: int, message: str) -> None:
    '''Reject oversized bijective repeats and symbols outside the MTF alphabet.'''
    # Codes 0 and 1 denote RUN_0/RUN_1 in the first case; in the second,
    # symbol 2 requires a nonexistent nonzero MTF index.
    lengths = (1, 1) if len(values) == 2 else (1, 0, 1)
    with pytest.raises(InvalidPatch, match=message):
        tuple(_mtf_values(bit_reader(bits), _Huffman(lengths, 20), values, count, skip))


@pytest.mark.parametrize('codec', ('djw', 'fgk'))
def test_empty_and_truncated_secondary(codec: str) -> None:
    '''Both Huffman codecs require nonempty output and enough encoded bits.'''
    section = _Section(BytesIO(), 0, 0)
    output = cast('RWBinaryFile', BytesIO())
    with pytest.raises(InvalidPatch, match='Empty'):
        if codec == 'djw':
            decompress_djw(section, 0, output)
        else:
            FGKDecoder().decompress(section, 0, output)
    with pytest.raises(InvalidPatch):
        if codec == 'djw':
            decompress_djw(section, 1, output)
        else:
            FGKDecoder().decompress(section, 1, output)


def test_huffman_trailing_data() -> None:
    '''Whole unused bytes are rejected even though final-byte padding is ignored.'''
    with pytest.raises(InvalidPatch, match='Trailing'):
        bit_reader('000000000').finish()


def test_invalid_fgk_unseen_rank() -> None:
    '''After introducing one symbol, rank 255 exceeds the 255 remaining symbols.'''
    decoder = FGKDecoder()
    bits = bit_reader('00000000' + '0' + '11111111')
    assert decoder.read(bits) == 0
    with pytest.raises(InvalidPatch, match='unseen'):
        decoder.read(bits)


def djw_zero_payload(groups: int, size: int) -> bytes:
    '''Encode simple DJW groups with only symbol 0 and a one-bit code.

    The meta-alphabet has two-bit codes for RUN_0, RUN_1, MTF rank 1,
    and MTF rank 13. The initial length alphabet places length 1 at rank 13.
    The first table defines length 1 for byte 0 and length 0 for the rest.
    Subsequent groups inherit zero lengths from that first table.
    '''
    bits = f'{groups - 1:03b}'
    if groups > 1:
        bits += '00000'  # Five-byte sectors.
    bits += '1000'  # Fifteen meta-code lengths, eight beyond the base seven.
    bits += ''.join('0010' if index in (0, 1, 2, 14) else '0000' for index in range(15))
    bits += '11' + '10' + '01' * 7  # Length 1, length 0, then 254 repeated zeros.
    if groups > 1:
        bits += '10'  # Rank 1 introduces length 1 for the next group's byte 0.
        bits += '001001000'  # Selector code lengths: 1, 1, 0.
        repeats = (size + 4) // 5
        while repeats:
            digit = (repeats - 1) % 2
            bits += str(digit)
            repeats = (repeats - 1) // 2
    return bit_bytes(bits + '0' * size)


@pytest.mark.parametrize('groups, size', ((1, 65537), (2, 327681)))
def test_djw_large_buffers(groups: int, size: int) -> None:
    '''Large output and selector streams flush without retaining entire sections.'''
    payload = djw_zero_payload(groups, size)
    output = BytesIO()
    decompress_djw(_Section(BytesIO(payload), 0, len(payload)), size, cast('RWBinaryFile', output))
    assert output.getvalue() == b'\x00' * size


def test_repeat_left_over_after_inherited_zeros() -> None:
    '''Inherited zero lengths cannot hide an unfinished repetition at table end.'''
    # RUN_0, MTF rank 1, RUN_1: the last repeat covers two explicit
    # values, but the final position inherits a zero instead of consuming it.
    with pytest.raises(InvalidPatch, match='repetition'):
        tuple(_mtf_values(bit_reader('01110'), _Huffman((1, 2, 2), 20), [0, 1], 5, 2))
