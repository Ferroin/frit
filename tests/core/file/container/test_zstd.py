# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for zstd streams produced independently by the standard library.

   Stream operations follow https://docs.python.org/3/library/compression.zstd.html
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'compression',
    'frit.core.file.container.zstd',
    'io',
    'pytest',
    'typing',
)

from compression import zstd
from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.file.container.zstd import Zstd

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


@pytest.mark.parametrize('payload', (b'', b'compressed payload\0\xff' * 100))
def test_read_create_write(payload: bytes, tmp_path: Path) -> None:
    '''Streams MUST read independent fixtures and write independently decodable output.'''
    source = tmp_path / 'source.zst'
    source.write_bytes(zstd.compress(payload))
    node = Zstd(source)
    with node.open('r') as stream:
        assert stream.read() == payload
    assert Zstd._structure_match(source)
    target = tmp_path / 'target.zst'
    result = Zstd._create_from_stream(BytesIO(payload), target)
    assert isinstance(result, Zstd)
    assert zstd.decompress(target.read_bytes()) == payload
    writable = tmp_path / 'writable.zst'
    with Zstd(writable).open('w') as stream:
        stream.write(payload)
    assert zstd.decompress(writable.read_bytes()) == payload


def test_missing_source(tmp_path: Path) -> None:
    '''A nonexistent path MUST fail the structure check.'''
    assert not Zstd._structure_match(tmp_path / 'missing.zst')


def test_invalid_compressed_stream(tmp_path: Path) -> None:
    '''A filename alone MUST NOT identify an invalid compressed stream.'''
    source = tmp_path / 'invalid.zstd'
    source.write_bytes(b'invalid compressed data')
    assert not Zstd._structure_match(source)
