# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Normalization vectors based on the original NINJA tool’s *_read routines.

https://github.com/vector-man/ninja2/blob/master/ninja2.php
RUP’s wire specification does not define preprocessing. These cases follow
that implementation where the specification is incomplete, using bundled
homebrew images where available. Small synthetic containers cover UNIF,
N64, and Lynx representations and malformed input, not commercial ROMs.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.patch.exceptions', 'frit.core.file.patch.rup', 'frit.core.file.patch.rup_rom',
    'io', 'pytest', 'tests.core.file.patch.helpers', 'typing', 'zlib',
)

import zlib

from io import BytesIO
from typing import TYPE_CHECKING, cast

import pytest

from frit.core.file.patch.exceptions import InvalidSource
from frit.core.file.patch.rup import RUPPatch
from frit.core.file.patch.rup_rom import ROMImage, normalize

from .helpers import rup_entry as entry, rup_header as header

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.types.file import RWBinaryFile


def chunk(tag: bytes, data: bytes) -> bytes:
    return tag + len(data).to_bytes(4, 'little') + data


@pytest.mark.parametrize('kind, prefix, payload, expected_prefix', (
    (1, bytes(8) + b'\xaa\xbb' + bytes(502), b'abcdefgh', bytes(8) + b'\xaa\xbb' + bytes(502)),
    (9, b'LYNX' + bytes(60), b'abcdefgh', b'LYNX' + bytes(60)),
    (4, b'', b'\x37\x80\x40\x12abcdefgh', b''),
))
def test_platform_headers(kind: int, prefix: bytes, payload: bytes, expected_prefix: bytes, tmp_path: Path) -> None:
    raw = prefix + payload
    expected = b'\x80\x37\x12\x40badcfehg' if kind == 4 else payload
    image = normalize(raw, kind)
    assert image.data == expected
    if image.prefix:
        assert image.restore(b'changed!') == expected_prefix + b'changed!'
    path = tmp_path / 'platform.rup'
    path.write_bytes(header() + entry(expected, b'changed!', kind=kind) + b'\0')
    with RUPPatch(path, BytesIO(raw)) as patch:
        assert patch.size == len(expected_prefix) + 8
        assert patch.read() == expected_prefix + b'changed!'


def test_nes_homebrew(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    data = get_test_data('240pee.nes').read_bytes()
    assert data[:4] == b'NES\x1a'
    image = normalize(data, 1)
    assert image.data == data[0x10:]
    target = bytes((image.data[0] ^ 255,)) + image.data[1:]
    path = tmp_path / 'nes.rup'
    path.write_bytes(header() + entry(image.data, target, kind=1) + b'\0')
    with RUPPatch(path, BytesIO(data)) as patch:
        assert patch.read() == data[:0x10] + target


@pytest.mark.parametrize('size', (2, 8, 12))
def test_unif(size: int, tmp_path: Path) -> None:
    prefix = b'UNIF' + bytes(28)
    container = prefix + chunk(b'NAME', b'homebrew\0') + chunk(b'PRG0', b'abcd') + chunk(b'CHR0', b'efgh')
    image = normalize(container, 1)
    assert image.data == b'abcdefgh'
    target = b'X' * size
    path = tmp_path / 'unif.rup'
    path.write_bytes(header() + entry(image.data, target, kind=1) + b'\0')
    expected = prefix + chunk(b'NAME', b'homebrew\0') + chunk(b'PRG0', target[:4]) + chunk(b'CHR0', target[4:])
    if size != 8:
        with pytest.raises(InvalidSource, match='resize'):
            RUPPatch(path, BytesIO(container))
    else:
        with RUPPatch(path, BytesIO(container)) as patch:
            assert patch.read() == expected
            assert patch.size == len(expected)


@pytest.mark.parametrize('kind, name, alignment', (
    (5, 'gb240p.gb', 0x4000), (8, 'synthetic.sms', 0x1000),
))
def test_copier_headers(kind: int, name: str, alignment: int, get_test_data: Callable[[str], Path]) -> None:
    data = get_test_data(name).read_bytes()
    assert len(data) % alignment == 0
    image = normalize(bytes(512) + data, kind)
    assert image.data == data
    assert image.restore(data) == data
    assert normalize(data, kind).data == data


@pytest.mark.parametrize('kind, name', ((6, 'synthetic.sms'), (7, '240pSuite_emu.md')))
@pytest.mark.parametrize('even_first', (False, True))
def test_smd(kind: int, name: str, even_first: bool, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    data = get_test_data(name).read_bytes()
    assert normalize(data, kind).data == data
    blocks = []
    for offset in range(0, len(data), 0x4000):
        block = data[offset:offset + 0x4000]
        blocks.append(block[::2] + block[1::2] if even_first else block[1::2] + block[::2])
    prefix = bytes(8) + b'\xaa\xbb' + bytes(502)
    smd = prefix + b''.join(blocks)
    assert normalize(smd, kind, smd_even_first=even_first).data == data
    target = bytes((data[0] ^ 255,)) + data[1:]
    path = tmp_path / 'smd.rup'
    path.write_bytes(header() + entry(data, target, kind=kind) + b'\0')
    with RUPPatch(path, BytesIO(smd)) as patch:
        assert patch.read() == target


def test_snes_homebrew(get_test_data: Callable[[str], Path]) -> None:
    data = get_test_data('240pSuite.sfc').read_bytes()
    assert normalize(data, 3).data == data
    prefix = bytearray(512)
    prefix[0x1e8:0x1ec] = b'NSRT'
    image = normalize(bytes(prefix) + data, 3)
    assert image.data == data
    assert image.restore(data) == bytes(prefix) + data


@pytest.mark.parametrize('count', (2, 80, 96, 192))
@pytest.mark.parametrize('ufo', (False, True))
def test_snes_interleaving(count: int, ufo: bool) -> None:
    # Bank IDs make the reference’s address permutations observable. A
    # checksum/complement pair at LoROM location signals interleaved HiROM.
    banks = [bytes((index,)) * 0x8000 for index in range(count)]
    if count == 80 and not ufo:
        order = (*range(1, 80, 2), *range(64, 80, 2), *range(32, 64, 2), *range(0, 32, 2))
    elif count == 96 and not ufo:
        order = (*range(1, 96, 2), *range(64, 96, 2), *range(0, 64, 2))
    elif count == 192 and not ufo:
        order = (*range(129, 192, 2), *range(128, 192, 2), *range(1, 128, 2), *range(0, 128, 2))
    else:
        order = (*range(1, count, 2), *range(0, count, 2))
    interleaved = bytearray(b''.join(banks[index] for index in order))
    interleaved[0x7fd5] = 1
    interleaved[0x7fdc:0x7fe0] = b'\x34\x12\xcb\xed'
    prefix = bytearray(512)
    if ufo:
        prefix[0x08:0x10] = b'SUPERUFO'
    result = normalize(bytes(prefix) + bytes(interleaved), 3).data
    assert tuple(result[offset] for offset in range(0, len(result), 0x8000)) == tuple(range(count))


@pytest.mark.parametrize('kind, data', (
    (1, b'UNIF'), (1, b'UNIF' + bytes(28) + b'x'),
    (1, b'UNIF' + bytes(28) + b'PRG0\x01\0\0\0'),
    (1, b'UNIF' + bytes(28) + chunk(b'NAME', b'test')),
    (4, b'\x37\x80\x40\x12x'),
    (6, bytes(8) + b'\xaa\xbb' + bytes(503)),
    (7, bytes(8) + b'\xaa\xbb' + bytes(503)),
    (3, bytes(0x7fd5) + b'\x01' + bytes(6) + b'\x34\x12\xcb\xed' + bytes(32)),
))
def test_malformed(kind: int, data: bytes, tmp_path: Path) -> None:
    with pytest.raises(InvalidSource):
        normalize(data, kind)
    path = tmp_path / 'invalid-source.rup'
    path.write_bytes(header() + entry(b'abcd', b'ABCD', kind=kind) + b'\0')
    with RUPPatch(path) as patch:
        assert not patch.verify(BytesIO(data))


def test_plain_image() -> None:
    image = ROMImage(data=b'abc')
    assert image.restore(b'xyz') == b'xyz'
    for kind in (0, 2, 4, 9):
        assert normalize(b'plain', kind).data == b'plain'


def test_unif_checksum_round_trip(tmp_path: Path) -> None:
    '''PCKn/CCKn are little-endian CRC32 values (NESdev’s UNIF specification).

    https://www.nesdev.org/wiki/UNIF
    '''
    prefix = b'UNIF\x05\0\0\0' + bytes(24)
    source = b'abcdEFGH'
    target = b'ABCD1234'
    container = prefix + chunk(b'MAPR', b'NROM\0')
    container += chunk(b'PCK0', zlib.crc32(source[:4]).to_bytes(4, 'little')) + chunk(b'PRG0', source[:4])
    container += chunk(b'CCK0', zlib.crc32(source[4:]).to_bytes(4, 'little')) + chunk(b'CHR0', source[4:])
    path = tmp_path / 'checksum.rup'
    path.write_bytes(header() + entry(source, target, kind=1) + b'\0')
    with RUPPatch(path, BytesIO(container)) as patch:
        result = patch.read()
        assert chunk(b'PCK0', zlib.crc32(target[:4]).to_bytes(4, 'little')) in result
        assert chunk(b'CCK0', zlib.crc32(target[4:]).to_bytes(4, 'little')) in result
    with RUPPatch(path, BytesIO(result)) as reverse:
        assert reverse.read() == container


@pytest.mark.parametrize('extra', (
    chunk(b'PCK0', b'x'), chunk(b'PCK0', bytes(4)), chunk(b'CCK0', bytes(4)), chunk(b'PRG0', b'other'),
))
def test_bad_unif_metadata(extra: bytes) -> None:
    with pytest.raises(InvalidSource):
        normalize(b'UNIF' + bytes(28) + chunk(b'PRG0', b'abcd') + extra, 1)


@pytest.mark.parametrize('kind, prefix', ((1, b'NES\x1a' + bytes(12)), (9, b'LYNX' + bytes(60))))
def test_preserved_header_resize_rejected(kind: int, prefix: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'unsafe-resize.rup'
    path.write_bytes(header() + entry(b'original', b'new', kind=kind) + b'\0')
    with RUPPatch(path) as patch:
        source = BytesIO(prefix + b'original')
        target = BytesIO(b'untouched')
        assert not patch.verify(source)
        with pytest.raises(InvalidSource, match='resize'):
            patch.apply(source, cast('RWBinaryFile', target))
        assert target.getvalue() == b'untouched'
    with pytest.raises(InvalidSource):
        normalize(prefix[:4], kind)


@pytest.mark.parametrize('kind, data', ((3, b'x'), (5, b'x'), (8, b'x'), (6, bytes(8) + b'\xaa\xbb')))
def test_truncated_copier_headers(kind: int, data: bytes) -> None:
    with pytest.raises(InvalidSource, match='Truncated'):
        normalize(data, kind)


def test_unif_chunk_budget() -> None:
    data = b'UNIF' + bytes(28) + chunk(b'PRG0', b'abcd')
    with pytest.raises(InvalidSource, match='budget'):
        normalize(data, 1, max_chunks=0)
    assert normalize(data, 1, max_chunks=None).data == b'abcd'
