# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.file.patch.bps'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.patch.bps',
    'hashlib',
    'io',
    'pytest',
    'typing',
    'zlib',
)

import zlib

from hashlib import shake_256
from io import BytesIO
from typing import TYPE_CHECKING, cast

import pytest

from frit.file.patch.bps import BPSActionID, BPSPatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from gzip import GzipFile
    from pathlib import Path
    from typing import Final

    from frit.types.file import RWBinaryFile


class BoundedReader(BytesIO):
    '''Reject unbounded reads and optionally simulate an IO failure.'''
    __slots__ = ('fail',)

    def __init__(self: BoundedReader, data: bytes, fail: bool = False) -> None:
        super().__init__(data)
        self.fail = fail

    def read(self: BoundedReader, size: int | None = -1, /) -> bytes:
        assert size is not None and 0 <= size <= 1024 * 1024
        if self.fail:
            raise OSError('Read failed')
        return super().read(size)


VALID_PATCHES: Final = (
    (
        1024 * 1024,
        '1m-case1.bps',
        (
            (
                0x0000,
                4,
                b'\0\0\0\0',
            ),
            (
                0x00ff,
                4,
                b'\xff\xff\xff\xff',
            ),
            (
                0xff00,
                0x100,
                b'\x55' * 0x100,
            ),
        ),
    ),
    (
        1024 * 1024,
        '1m-case2.bps',
        (
            (
                0x0000,
                4,
                b'\0\0\0\0',
            ),
            (
                0x00ff,
                4,
                b'\xff\xff\xff\xff',
            ),
            (
                0xff00,
                0x100,
                b'\x55' * 0x100,
            ),
        ),
    ),
)


@pytest.mark.parametrize('s, p, e', VALID_PATCHES)
def test_BPSPatch_verify(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    compressed_empty_file: Callable[[int], GzipFile]
) -> None:
    '''Test BPSPatch.verify() with known valid patches.'''
    source = compressed_empty_file(s)
    patch = get_test_data(p)
    bps = BPSPatch(patch, source)
    bps.verify()


@pytest.mark.parametrize('s, p, e', VALID_PATCHES)
def test_BPSPatch_apply(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    empty_file: Callable[[int], RWBinaryFile]
) -> None:
    '''Test BPSPatch.apply() with known valid patches.'''
    source = empty_file(s)
    patch = get_test_data(p)
    bps = BPSPatch(patch)
    bps.apply(source)

    for offset, size, value in e:
        source.seek(offset)
        data = source.read(size)
        assert data == value


@pytest.mark.parametrize('original, modified, maximum', (
    (b'', b'', 0),
    (b'abc', b'', 0),
    (b'', b'abc', 1),
    (b'abc', b'abc', 1),
    (b'abcdefgh' * 100, b'abcdefgh' * 100, 1),
    (b'', b'x' * 10000, 2),
    (b'', b'abcdefgh' * 1000, 2),
    (b'abcdefghABCDEFGH', b'ABCDEFGHabcdefgh', 2),
    (bytes(range(256)) * 300, b'prefix!' + bytes(range(256)) * 300, 4),
    (b'a' * 70000, b'a' * 35000 + b'changed!' + b'a' * 35000, 4),
    (b'a' * 200, b'abcdefgh' * 100 + b'tail', 4),
))
def test_generate(original: bytes, modified: bytes, maximum: int, tmp_path: Path) -> None:
    '''Round-trip generation with action-count regression ceilings, not optimality assertions.'''
    source, target = BytesIO(original), BytesIO(modified)
    source.seek(min(1, len(original)))
    target.seek(min(2, len(modified)))
    positions = source.tell(), target.tell()
    data = BPSPatch.generate(source, target)
    assert (source.tell(), target.tell()) == positions
    path = tmp_path / 'generated.bps'
    path.write_bytes(data)
    patch = BPSPatch(path)
    assert patch.metadata == b''
    assert len(patch.actions) <= maximum
    assert patch.META.create
    with (tmp_path / 'output').open('w+b') as output:
        patch.apply(source, cast('RWBinaryFile', output))
        assert output.read() == modified


def test_generate_relative_offsets(tmp_path: Path) -> None:
    '''Copies support backward source and target relative offsets.'''
    original = bytes(range(256))
    modified = original[128:192] + original[:64] + b'abcdefgh' + original[128:192] + b'abcdefgh'
    path = tmp_path / 'offsets.bps'
    path.write_bytes(BPSPatch.generate(BytesIO(original), BytesIO(modified)))
    patch = BPSPatch(path)
    assert any(a.id == BPSActionID.SOURCE_COPY and a.rdo < 0 for a in patch.actions)
    with (tmp_path / 'output').open('w+b') as output:
        patch.apply(BytesIO(original), cast('RWBinaryFile', output))
        assert output.read() == modified


@pytest.mark.parametrize('size', (1, 7, 8, 9, 70000))
def test_generate_literals(size: int, tmp_path: Path) -> None:
    '''Exercise bounded reads and large literal runs with deterministic varied data.'''
    data = shake_256(b'BPS regression').digest(size)
    source, target = BoundedReader(b''), BoundedReader(data)
    patch_data = BPSPatch.generate(source, target)
    # Wire layout follows https://floating.muncher.se/byuu/bps/bps_spec.html.
    assert patch_data[:4] == b'BPS1'
    assert int.from_bytes(patch_data[-12:-8], 'little') == zlib.crc32(b'')
    assert int.from_bytes(patch_data[-8:-4], 'little') == zlib.crc32(data)
    assert int.from_bytes(patch_data[-4:], 'little') == zlib.crc32(patch_data[:-4])
    path = tmp_path / 'literal.bps'
    path.write_bytes(patch_data)
    patch = BPSPatch(path)
    assert len(patch.actions) <= 3
    with (tmp_path / 'output').open('w+b') as output:
        patch.apply(source, cast('RWBinaryFile', output))
        assert output.read() == data


def test_generate_failure() -> None:
    '''Restore both input positions after a failed read.'''
    source, target = BoundedReader(b'abcdefgh', fail=True), BoundedReader(b'target')
    source.seek(2)
    target.seek(3)
    with pytest.raises(OSError, match='Read failed'):
        BPSPatch.generate(source, target)
    assert (source.tell(), target.tell()) == (2, 3)


def test_generate_target_relative_offsets(tmp_path: Path) -> None:
    '''Exercise backward target relative offsets between distinct repeated blocks.'''
    a, b = b'abcdefghABCDEFGH', b'ijklmnopIJKLMNOP'
    data = a + b'1' * 8 + b + b'2' * 8 + a + b'3' * 8 + b + b'4' * 8 + b + b'5' * 8 + a
    path = tmp_path / 'target-offsets.bps'
    path.write_bytes(BPSPatch.generate(BytesIO(), BytesIO(data)))
    patch = BPSPatch(path)
    assert any(action.id == BPSActionID.TARGET_COPY and action.rdo < 0 for action in patch.actions)
    with (tmp_path / 'output').open('w+b') as output:
        patch.apply(BytesIO(), cast('RWBinaryFile', output))
        assert output.read() == data


@pytest.mark.parametrize('s, p, e', VALID_PATCHES)
def test_BPSPatch_read(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    compressed_empty_file: Callable[[int], GzipFile]
) -> None:
    '''Test BPSPatch.read() with known valid patches.'''
    source = compressed_empty_file(s)
    patch = get_test_data(p)
    bps = BPSPatch(patch, source)

    for offset, size, value in e:
        bps.seek(offset)
        data = bps.read(size)
        assert data == value
