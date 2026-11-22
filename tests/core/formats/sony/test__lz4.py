# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.sony._lz4.

   Expected encodings follow the LZ4 Block Format Description (lz4 doc/lz4_Block_format.md). The compressed vectors
   were produced by liblz4's high compression mode.
'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.sony._lz4 import decompress_lz4_block

from .ciso_builder import lz4_block

if TYPE_CHECKING:
    from typing import Final

#: Raw LZ4 blocks produced by liblz4, and the data they encode.
VECTORS: Final = (
    # Literal length extension byte, and a match with an offset smaller than its length.
    (
        b'The quick brown fox jumps over the lazy dog. ' * 3 + b'The lazy dog sleeps.',
        b'\xff\x1eThe quick brown fox jumps over the lazy dog. -\x00K\x04\x0e\x00\x80 sleeps.',
    ),
    # A match length extension longer than 255 bytes, and a match with offset 1.
    (b'abc' + b'x' * 600 + b'abcdefghijklmnop', b'Oabcx\x01\x00\xff\xffF\xf0\x01abcdefghijklmnop'),
    # A repeating four-byte pattern.
    (b'0123' * 100 + b'0123456789abcdef', b'O0123\x04\x00\xff~\xc0456789abcdef'),
)


@pytest.mark.parametrize(('data', 'encoded'), VECTORS)
def test_vectors(data: bytes, encoded: bytes) -> None:
    '''Blocks encoded by liblz4 MUST decode to the original data.'''
    assert decompress_lz4_block(encoded, len(data)) == data


@pytest.mark.parametrize('data', (
    b'',
    b'short',
    bytes(range(256)) * 3,
    b'\0' * 5000 + b'end of data',
    b'ab' + b'c' * 20 + bytes(range(40)) + b'd' * 300 + b'0123456789abcdef',
))
def test_round_trip(data: bytes) -> None:
    '''Blocks with long literal runs and long matches MUST decode to the original data.'''
    assert decompress_lz4_block(lz4_block(data), len(data)) == data


@pytest.mark.parametrize(('data', 'encoded'), VECTORS)
def test_partial(data: bytes, encoded: bytes) -> None:
    '''Decoding MUST stop once the requested size is produced, ignoring the rest of the block and any padding.'''
    block = encoded + bytes(16)
    for size in (0, 1, 4, 50, len(data) - 1, len(data)):
        assert decompress_lz4_block(block, size) == data[:size]


@pytest.mark.parametrize('encoded', (
    '',  # No token.
    'f0',  # Missing literal length extension.
    'f0ff',  # Literal length extension ending at the end of the block.
    '40616263',  # Truncated literals.
    '1061',  # Missing match offset.
    '106101',  # Truncated match offset.
    '1061fe',  # Truncated match offset.
    '10610000',  # Zero match offset.
    '10610200',  # Match offset before the start of the output.
    '1f610100',  # Missing match length extension.
    '1f610100ff',  # Match length extension ending at the end of the block.
    '00',  # Block ends before producing the requested data.
))
def test_invalid(encoded: str) -> None:
    '''Malformed and truncated blocks MUST be rejected.'''
    with pytest.raises(ValueError):
        decompress_lz4_block(bytes.fromhex(encoded), 64)
