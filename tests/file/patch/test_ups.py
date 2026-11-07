# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.file.patch.ups'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.types.format',
    'frit.file',
    'frit.file.patch.ups',
    'io',
    'pytest',
    'typing',
    'zlib',
)

import zlib

from io import BytesIO
from typing import TYPE_CHECKING, Final, cast

import pytest

from frit.file import open_file
from frit.file.patch.ups import UPSPatch
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from gzip import GzipFile
    from pathlib import Path

    from frit.types.file import RWBinaryFile

VALID_PATCHES: Final = (
    (
        1024 * 1024,
        '1m-case1.ups',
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
def test_UPSPatch_verify(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    compressed_empty_file: Callable[[int], GzipFile]
) -> None:
    '''Test UPSPatch.verify() with known valid patches.'''
    source = compressed_empty_file(s)
    patch = get_test_data(p)
    ups = UPSPatch(patch, source)
    ups.verify()


@pytest.mark.parametrize('s, p, e', VALID_PATCHES)
def test_UPSPatch_apply(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    empty_file: Callable[[int], RWBinaryFile]
) -> None:
    '''Test UPSPatch.apply() with known valid patches.'''
    source = empty_file(s)
    patch = get_test_data(p)
    ups = UPSPatch(patch)
    ups.apply(source)

    for offset, size, value in e:
        source.seek(offset)
        data = source.read(size)
        assert data == value


@pytest.mark.parametrize('source, target, body', (
    (b'', b'', b''),
    (b'abc', b'abc', b''),
    (b'a', b'b', b'\x80\x03\x00'),
    (b'abc', b'axc', b'\x81\x1a\x00'),
    (b'abc', b'xbc', b'\x80\x19\x00'),
    (b'abcde', b'xbcyz', b'\x80\x19\x00\x81\x1d\x1f\x00'),
    (b'abcde', b'xbcye', b'\x80\x19\x00\x81\x1d\x00'),
    (b'abc', b'a', b'\x81\x62\x63\x00'),
    (b'a', b'abc', b'\x81\x62\x63\x00'),
    (b'a', b'a\0', b''),
    (b'a\0', b'a', b''),
))
def test_generate_records(source: bytes, target: bytes, body: bytes, tmp_path: Path) -> None:
    '''UPS output MUST follow byuu's spec: https://github.com/btimofeev/UniPatcher/wiki/UPS.'''
    src = BytesIO(source)
    tgt = BytesIO(target)
    src.seek(len(source))
    tgt.seek(len(target))
    data = UPSPatch.generate(src, tgt)
    header = b'UPS1' + bytes((len(source) | 0x80, len(target) | 0x80))
    checksums = zlib.crc32(source).to_bytes(4, 'little') + zlib.crc32(target).to_bytes(4, 'little')
    expected = header + body + checksums
    assert data == expected + zlib.crc32(expected).to_bytes(4, 'little')
    assert src.tell() == len(source)
    assert tgt.tell() == len(target)
    if len(source) == len(target):
        path = tmp_path / 'generated.ups'
        path.write_bytes(data)
        output = tmp_path / 'output'
        with UPSPatch(path) as patch, output.open('w+b') as destination:
            patch.apply(BytesIO(source), cast('RWBinaryFile', destination))
        assert output.read_bytes() == target


def test_generate_multibyte_offset() -> None:
    '''The first relative offset MUST count all preceding unchanged bytes.'''
    source = b'a' * 129 + b'b'
    target = b'a' * 129 + b'c'
    data = UPSPatch.generate(BytesIO(source), BytesIO(target))
    # Size 130 encodes as 02 80, offset 129 as 01 80; b XOR c is 01.
    assert data[:-0xc] == b'UPS1\x02\x80\x02\x80\x01\x80\x01\x00'


@pytest.mark.parametrize('s, p, e', VALID_PATCHES)
def test_UPSPatch_read(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    compressed_empty_file: Callable[[int], GzipFile]
) -> None:
    '''Test UPSPatch.read() with known valid patches.'''
    source = compressed_empty_file(s)
    patch = get_test_data(p)
    ups = UPSPatch(patch, source)

    for offset, size, value in e:
        ups.seek(offset)
        data = ups.read(size)
        assert data == value


def test_file_info_position_independent(tmp_path: Path) -> None:
    '''Matching and parsing a FileObjectInfo positioned at EOF use the complete patch.'''
    path = tmp_path / 'patch.ups'
    path.write_bytes(UPSPatch.generate(BytesIO(b'A' * 16), BytesIO(b'B' * 16)))
    info = open_file(path)
    end = info.file.seek(0, 2)
    assert UPSPatch.file_match(info) == FormatMatch.FULL_MATCH
    assert info.file.tell() == end
    with UPSPatch(info) as patch, UPSPatch(path) as expected:
        assert patch == expected
