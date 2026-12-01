# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for zstd streams produced independently by the standard library.

   Stream operations follow https://docs.python.org/3/library/compression.zstd.html
'''

from io import BytesIO
from typing import TYPE_CHECKING, Final
lazy from compression import zstd

import pytest

lazy from frit.core.file.container.zstd import Zstd

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import Self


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


# The structure of Zstandard frames used below follows RFC 8878: https://www.rfc-editor.org/rfc/rfc8878
_MAGIC: Final = (0xFD2F_B528).to_bytes(4, 'little')
_SKIPPABLE: Final = (0x184D_2A53).to_bytes(4, 'little') + (5).to_bytes(4, 'little') + b'skips'


def _block(data: bytes, *, last: bool = True, kind: int = 0) -> bytes:
    '''Encode a block (section 3.1.1.2): raw blocks hold their data, and RLE blocks repeat one byte `len(data)` times.'''
    header = int(last) | kind << 1 | len(data) << 3
    return header.to_bytes(3, 'little') + (data[:1] if kind == 1 else data)


def _frame(
    blocks: bytes,
    size: int | None,
    *,
    size_bytes: int = 0,
    single_segment: bool = True,
    dictionary: bytes = b'',
    checksum: bytes = b'',
) -> bytes:
    '''Encode a frame (section 3.1.1) holding the given blocks, recording `size` in a field of `size_bytes` bytes.'''
    if size is None:
        flag, field = 0, b''
    else:
        flag = {1: 0, 2: 1, 4: 2, 8: 3}[size_bytes]
        field = (size - 0x100 if size_bytes == 2 else size).to_bytes(size_bytes, 'little')

    descriptor = flag << 6 | int(single_segment) << 5 | int(bool(checksum)) << 2 | {0: 0, 1: 1, 2: 2, 4: 3}[len(dictionary)]
    # A window descriptor of 0x58 gives a window of 2 MiB (section 3.1.1.1.2).
    window = b'' if single_segment else b'\x58'
    return _MAGIC + bytes((descriptor,)) + window + dictionary + field + blocks + checksum


def _decoded(data: bytes) -> int:
    '''The amount of data the zstd module reads from a file.'''
    with zstd.open(BytesIO(data)) as stream:
        return len(stream.read())


_DATA: Final = bytes(range(0x100)) * 0x180


def _sized() -> Iterator[tuple[str, bytes]]:
    yield 'stdlib', zstd.compress(_DATA)
    yield 'stdlib-checksum', zstd.compress(_DATA, options={zstd.CompressionParameter.checksum_flag: 1})
    yield 'size-1', _frame(_block(b'small'), 5, size_bytes=1)
    yield 'size-2', _frame(_block(_DATA[:0x12C]), 0x12C, size_bytes=2)
    yield 'size-4', _frame(_block(_DATA[:0x8000], last=False) + _block(_DATA[0x8000:]), len(_DATA), size_bytes=4, single_segment=False)
    yield 'size-8', _frame(_block(b'small'), 5, size_bytes=8, single_segment=False)
    yield 'rle', _frame(_block(b'r' * 0x400, kind=1), 0x400, size_bytes=2)
    yield 'empty-frame', _frame(_block(b''), 0, size_bytes=1)
    yield 'frames', zstd.compress(_DATA) + _SKIPPABLE + _frame(_block(b'small'), 5, size_bytes=1)
    yield 'skippable', _SKIPPABLE


@pytest.mark.parametrize('data', tuple(pytest.param(data, id=name) for name, data in _sized()))
def test_recorded_size(data: bytes, tmp_path: Path) -> None:
    '''The size MUST be the sum of the content sizes of every frame, as read by the zstd module.'''
    source = tmp_path / 'source.zst'
    source.write_bytes(data)
    assert Zstd(source).recorded_size() == _decoded(data)


@pytest.mark.parametrize('size', (1, 2, 4))
def test_recorded_size_dictionary(size: int, tmp_path: Path) -> None:
    '''The dictionary ID field (section 3.1.1.1.3) MUST be skipped whatever its size.'''
    source = tmp_path / 'source.zst'
    source.write_bytes(_frame(_block(b'small'), 5, size_bytes=1, dictionary=bytes(range(1, size + 1))))
    assert Zstd(source).recorded_size() == 5


def _unsized() -> Iterator[tuple[str, bytes]]:
    valid = _frame(_block(b'small'), 5, size_bytes=1)
    streamed = BytesIO()
    with zstd.open(streamed, 'wb') as stream:
        stream.write(_DATA)
    yield 'unrecorded', streamed.getvalue()
    yield 'unrecorded-multi-segment', _frame(_block(b'small'), None, single_segment=False)
    yield 'empty-file', b''
    yield 'trailing-data', valid + b'junk'
    yield 'trailing-bytes', valid + b'\x28\xb5'
    yield 'skippable-size-truncated', _SKIPPABLE[:6]
    yield 'skippable-beyond-end', _SKIPPABLE[:-1]
    yield 'reserved-bit', _MAGIC + bytes((valid[4] | 0x08,)) + valid[5:]
    yield 'descriptor-missing', _MAGIC
    yield 'size-truncated', _frame(b'', 5, size_bytes=8)[:-4]
    yield 'block-header-truncated', valid[:-4]
    yield 'reserved-block', _frame(_block(b'small', kind=3), 5, size_bytes=1)
    yield 'block-beyond-end', valid[:-1]
    yield 'block-not-last', _frame(_block(b'small', last=False), 5, size_bytes=1)
    yield 'checksum-beyond-end', _frame(_block(b'small'), 5, size_bytes=1, checksum=b'\0\0')


@pytest.mark.parametrize('data', tuple(pytest.param(data, id=name) for name, data in _unsized()))
def test_recorded_size_unavailable(data: bytes, tmp_path: Path) -> None:
    '''No size MUST be returned unless every frame records its content size and the file holds nothing but complete frames.'''
    source = tmp_path / 'source.zst'
    source.write_bytes(data)
    assert Zstd(source).recorded_size() is None


@pytest.mark.parametrize('payload', (b'', b'payload', _DATA * 0x10))
def test_create_records_size(payload: bytes, tmp_path: Path) -> None:
    '''Created files MUST hold one frame that records its content size (RFC 8878, section 3.1.1.1.4).'''
    target = tmp_path / 'target.zst'
    created = Zstd._create_from_stream(BytesIO(payload), target)
    assert zstd.get_frame_info(target.read_bytes()).decompressed_size == len(payload)
    assert zstd.get_frame_size(target.read_bytes()) == target.stat().st_size
    assert created.recorded_size() == len(payload)
    assert zstd.decompress(target.read_bytes()) == payload


class _ChangingSource(BytesIO):
    '''A stream that reports a size of `reported` bytes when seeking to its end, whatever it holds.'''

    __slots__ = ('reported',)

    def __init__(self: Self, data: bytes, reported: int) -> None:
        super().__init__(data)
        self.reported = reported

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        if whence == 2:
            super().seek(0, 2)
            return self.reported
        return super().seek(offset, whence)


@pytest.mark.parametrize('reported', (4, 0x20_0000))
def test_create_source_changes_size(reported: int, tmp_path: Path) -> None:
    '''A source that holds more or less data than its size when compression starts MUST fail instead of writing a bad frame.'''
    with pytest.raises(OSError, match='changed size'):
        Zstd._create_from_stream(_ChangingSource(_DATA * 0x10, reported), tmp_path / 'target.zst')
