# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.file.patch.ips'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.patch.bps',
    'frit.types.format',
    'frit.file',
    'frit.file.patch.ips',
    'frit.file.patch.exceptions',
    'io',
    'pytest',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING, Final, cast

import pytest

from frit.file import open_file
from frit.file.patch.bps import BPSPatch
from frit.file.patch.exceptions import InvalidTarget
from frit.file.patch.ips import IPSPatch
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from gzip import GzipFile
    from pathlib import Path

    from frit.types.file import RWBinaryFile

VALID_PATCHES: Final = (
    (
        1024 * 1024,
        '1m-case1.ips',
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
        '1m-case2.ips',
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
def test_IPSPatch_verify(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    compressed_empty_file: Callable[[int], GzipFile]
) -> None:
    '''Test IPSPatch.verify() with known valid patches.'''
    source = compressed_empty_file(s)
    patch = get_test_data(p)
    ips = IPSPatch(patch, source)
    ips.verify()


@pytest.mark.parametrize('s, p, e', VALID_PATCHES)
def test_IPSPatch_apply(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    empty_file: Callable[[int], RWBinaryFile]
) -> None:
    '''Test IPSPatch.apply() with known valid patches.'''
    source = empty_file(s)
    patch = get_test_data(p)
    ips = IPSPatch(patch)
    ips.apply(source)

    for offset, size, value in e:
        source.seek(offset)
        data = source.read(size)
        assert data == value


@pytest.mark.parametrize('source, target, offset, replacement', (
    (b'a', b'b', 0, b'b'),
    (b'abc', b'abX', 2, b'X'),
    (b'abc', b'XYZ', 0, b'XYZ'),
    (b'a', b'aXY', 1, b'XY'),
    (b'a', b'a\0', 1, b'\0'),
))
def test_generate_changed_suffix(source: bytes, target: bytes, offset: int, replacement: bytes, tmp_path: Path) -> None:
    '''Generation MUST flush a literal region at EOF (https://zerosoft.zophar.net/ips.php).'''
    data = IPSPatch.generate(BytesIO(source), BytesIO(target))
    expected = b'PATCH' + offset.to_bytes(3, 'big') + len(replacement).to_bytes(2, 'big') + replacement + b'EOF'
    assert data == expected
    path = tmp_path / 'suffix.ips'
    path.write_bytes(data)
    output = tmp_path / 'output'
    with IPSPatch(path) as patch, output.open('w+b') as destination:
        patch.apply(BytesIO(source), cast('RWBinaryFile', destination))
    assert output.read_bytes() == target


def test_generate_no_changes() -> None:
    '''An unchanged input MUST NOT gain an empty trailing record.'''
    assert IPSPatch.generate(BytesIO(b'abc'), BytesIO(b'abc')) == b'PATCHEOF'
    assert IPSPatch.generate(BytesIO(), BytesIO()) == b'PATCHEOF'


@pytest.mark.parametrize('target', (b'', b'a', b'XY'))
def test_generate_rejects_shrink(target: bytes) -> None:
    '''Unsupported truncation MUST fail before changing either stream cursor.'''
    source = BytesIO(b'abc')
    destination = BytesIO(target)
    source.seek(1)
    destination.seek(len(target))
    with pytest.raises(InvalidTarget):
        IPSPatch.generate(source, destination)
    assert source.tell() == 1
    assert destination.tell() == len(target)


@pytest.mark.parametrize('value', (0, 1, 0x62, 0xff))
@pytest.mark.parametrize('at_eof', (False, True))
def test_generate_rle_value(value: int, at_eof: bool, tmp_path: Path) -> None:
    '''RLE MUST encode exactly one value byte (https://zerosoft.zophar.net/ips.php).'''
    suffix = b'' if at_eof else b'\x7f'
    source = b'\x7f' * 4 + suffix
    target = bytes((value,)) * 4 + suffix
    data = IPSPatch.generate(BytesIO(source), BytesIO(target))
    assert data == b'PATCH\x00\x00\x00\x00\x00\x00\x04' + bytes((value,)) + b'EOF'
    path = tmp_path / 'rle.ips'
    path.write_bytes(data)
    output = tmp_path / 'output'
    with IPSPatch(path) as patch, output.open('w+b') as destination:
        patch.apply(BytesIO(source), cast('RWBinaryFile', destination))
    assert output.read_bytes() == target


@pytest.mark.parametrize('records, expected', (
    (b'\x00\x00\x02\x00\x02XY', b'abXYef'),
    (b'\x00\x00\x02\x00\x02XY\x00\x00\x03\x00\x01Z', b'abXZef'),
    (b'\x00\x00\x02\x00\x00\x00\x02X', b'abXXef'),
))
def test_read_all_overlaps(records: bytes, expected: bytes, tmp_path: Path) -> None:
    '''Reads MUST match IPS replacements for every overlap (https://zerosoft.zophar.net/ips.php).'''
    path = tmp_path / 'overlap.ips'
    path.write_bytes(b'PATCH' + records + b'EOF')
    with IPSPatch(path, BytesIO(b'abcdef')) as patch:
        assert patch.read() == expected
        assert patch.tell() == len(expected)
        for start in range(len(expected) + 1):
            for size in range(len(expected) + 2):
                patch.seek(start)
                result = patch.read(size)
                assert result == expected[start:start + size]
                assert patch.tell() == start + len(result)


@pytest.mark.parametrize('s, p, e', VALID_PATCHES)
def test_IPSPatch_read(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    compressed_empty_file: Callable[[int], GzipFile],
) -> None:
    '''Test IPSPatch.read() with known valid patches.'''
    source = compressed_empty_file(s)
    patch = get_test_data(p)
    ips = IPSPatch(patch, source)

    for offset, size, value in e:
        ips.seek(offset)
        data = ips.read(size)
        assert data == value


def test_file_info_position_independent(tmp_path: Path) -> None:
    '''Matching and parsing a FileObjectInfo positioned at EOF use the complete patch.'''
    path = tmp_path / 'patch.ips'
    path.write_bytes(IPSPatch.generate(BytesIO(b'A' * 16), BytesIO(b'B' * 16)))
    info = open_file(path)
    end = info.file.seek(0, 2)
    assert IPSPatch.file_match(info) == FormatMatch.FULL_MATCH
    assert info.file.tell() == end
    with IPSPatch(info) as patch, IPSPatch(path) as expected:
        assert patch == expected


@pytest.mark.parametrize('records, expected', (
    (b'\x00\x00\x04\x00\x03XYZ', b'abcdXYZ'),
    (b'\x00\x00\x06\x00\x02XY', b'abcd\0\0XY'),
    (b'\x00\x00\x02\x00\x00\x00\x04R', b'abRRRR'),
    (b'\x00\x00\x05\x00\x01X\x00\x00\x01\x00\x01Y', b'aYcd\0X'),
    (b'', b'abcd'),
))
def test_read_extends_source(records: bytes, expected: bytes, tmp_path: Path) -> None:
    '''Records past the source EOF MUST extend reads (https://zerosoft.zophar.net/ips.php).'''
    path = tmp_path / 'extend.ips'
    path.write_bytes(b'PATCH' + records + b'EOF')
    output = tmp_path / 'output'
    with IPSPatch(path) as patch, output.open('w+b') as destination:
        patch.apply(BytesIO(b'abcd'), cast('RWBinaryFile', destination))
    assert output.read_bytes() == expected
    with IPSPatch(path, BytesIO(b'abcd')) as patch:
        assert patch.size == len(expected)
        assert patch.read() == expected
        for start in range(len(expected) + 1):
            for size in range(len(expected) + 2):
                patch.seek(start)
                assert patch.read(size) == expected[start:start + size]


def test_convert_extending_patch(tmp_path: Path) -> None:
    '''Converting an extending IPS patch MUST preserve the extended data.'''
    path = tmp_path / 'extend.ips'
    path.write_bytes(b'PATCH\x00\x00\x04\x00\x03XYZEOF')
    converted = tmp_path / 'converted.bps'
    with IPSPatch(path, BytesIO(b'abcd')) as patch:
        converted.write_bytes(BPSPatch.convert(patch))
    output = tmp_path / 'output'
    with BPSPatch(converted) as patch, output.open('w+b') as destination:
        patch.apply(BytesIO(b'abcd'), cast('RWBinaryFile', destination))
    assert output.read_bytes() == b'abcdXYZ'
