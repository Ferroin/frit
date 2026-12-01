# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.patch.ups'''

from typing import TYPE_CHECKING, Final, cast
lazy import zlib

lazy from io import BytesIO

import pytest

from frit.core.file.patch.base import PatchLimits
lazy import frit.core.file.patch.ups as ups_module

lazy from frit.core.file import open_file
lazy from frit.core.file.patch.bps import BPSPatch
lazy from frit.core.file.patch.exceptions import ApplyFailed, InvalidPatch, InvalidSource
lazy from frit.core.file.patch.ups import UPSPatch
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import SequentialWriteStream

if TYPE_CHECKING:
    from collections.abc import Callable
    from gzip import GzipFile
    from pathlib import Path

    from frit.core.types.file import RWBinaryFile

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
    path = tmp_path / 'generated.ups'
    path.write_bytes(data)
    output = tmp_path / 'output'
    in_place = tmp_path / 'in-place'
    in_place.write_bytes(source)
    with UPSPatch(path) as patch, output.open('w+b') as destination, in_place.open('r+b') as file:
        patch.apply(BytesIO(source), cast('RWBinaryFile', destination))
        patch.apply(cast('RWBinaryFile', file))
    assert output.read_bytes() == target
    assert in_place.read_bytes() == target
    with UPSPatch(path, BytesIO(source)) as patch:
        assert patch.size == len(target)
        assert patch.read() == target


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


def _ups_patch(source: bytes, target: bytes, body: bytes, target_checksum: int | None = None) -> bytes:
    '''Build a UPS patch from a record body following byuu's UPS specification.'''
    data = b'UPS1' + bytes((len(source) | 0x80, len(target) | 0x80)) + body
    data += zlib.crc32(source).to_bytes(4, 'little')
    data += (zlib.crc32(target) if target_checksum is None else target_checksum).to_bytes(4, 'little')
    return data + zlib.crc32(data).to_bytes(4, 'little')


def test_header_stops_at_checksum_trailer(tmp_path: Path) -> None:
    '''A UPS size integer MUST terminate within the body.'''
    path = tmp_path / 'header.ups'
    data = b'UPS1\x80\x00\x80' + bytes(7)
    path.write_bytes(data + zlib.crc32(data).to_bytes(4, 'little'))
    with pytest.raises(InvalidPatch, match='Invalid UPS header'):
        UPSPatch(path)

    path.write_bytes(_ups_patch(b'', b'', b''))
    with UPSPatch(path) as patch:
        assert not patch.records

def test_apply_discards_records_past_target(tmp_path: Path) -> None:
    '''Record bytes beyond the target size MUST NOT be written to the output.'''
    path = tmp_path / 'shrink.ups'
    # XOR 'abcd' at offset 0 into 'xycd', then XOR two bytes past the two-byte target.
    path.write_bytes(_ups_patch(b'abcd', b'xy', b'\x80\x19\x1b\x07\x07\x00'))
    output = tmp_path / 'output'
    with UPSPatch(path) as patch, output.open('w+b') as destination:
        patch.apply(BytesIO(b'abcd'), cast('RWBinaryFile', destination))
    assert output.read_bytes() == b'xy'


def test_apply_rejects_target_checksum(tmp_path: Path) -> None:
    '''A target checksum mismatch MUST fail without modifying an in-place target.'''
    path = tmp_path / 'bad-target.ups'
    path.write_bytes(_ups_patch(b'abc', b'xbc', b'\x80\x19\x00', target_checksum=0))
    in_place = tmp_path / 'in-place'
    in_place.write_bytes(b'abc')
    with UPSPatch(path) as patch, in_place.open('r+b') as file:
        with pytest.raises(ApplyFailed):
            patch.apply(cast('RWBinaryFile', file))
    assert in_place.read_bytes() == b'abc'


@pytest.mark.parametrize('source', (b'abd', b'abcd'))
def test_apply_rejects_source(source: bytes, tmp_path: Path) -> None:
    '''A source size or checksum mismatch MUST be rejected.'''
    path = tmp_path / 'patch.ups'
    path.write_bytes(_ups_patch(b'abc', b'xbc', b'\x80\x19\x00'))
    output = tmp_path / 'output'
    with UPSPatch(path) as patch, output.open('w+b') as destination:
        with pytest.raises(InvalidSource):
            patch.apply(BytesIO(source), cast('RWBinaryFile', destination))


def test_convert_checksum_count(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Converting a UPS patch MUST NOT checksum the source once per read.'''
    source = bytes(range(256)) * 256
    target = bytearray(source)
    target[100:200] = bytes(100)
    path = tmp_path / 'patch.ups'
    path.write_bytes(UPSPatch.generate(BytesIO(source), BytesIO(bytes(target))))
    calls = [0]
    original = ups_module.file_crc32

    def counting(file: BytesIO) -> int:
        calls[0] += 1
        return original(file)

    monkeypatch.setattr(ups_module, 'file_crc32', counting)
    with UPSPatch(path, BytesIO(source)) as patch:
        converted = BPSPatch.convert(patch)
    assert calls[0] <= 5
    output = tmp_path / 'output'
    converted_path = tmp_path / 'converted.bps'
    converted_path.write_bytes(converted)
    with BPSPatch(converted_path) as bps, output.open('w+b') as destination:
        bps.apply(BytesIO(source), cast('RWBinaryFile', destination))
    assert output.read_bytes() == bytes(target)


@pytest.mark.parametrize('source', (b'old sourcex', b'old sourcf'))
def test_source_mismatch(source: bytes, tmp_path: Path) -> None:
    '''Attaching a source whose size or checksum differs from the patch MUST raise InvalidSource.'''
    path = tmp_path / 'mismatch.ups'
    path.write_bytes(UPSPatch.generate(BytesIO(b'old source'), BytesIO(b'new data!!')))

    with pytest.raises(InvalidSource):
        UPSPatch(path, BytesIO(source))


def test_equality_ignores_source(tmp_path: Path) -> None:
    '''Attaching a source does not change patch equality or hashing.'''
    path = tmp_path / 'patch.ups'
    path.write_bytes(_ups_patch(b'abcd', b'xbcd', b'\x80\x19\x00'))
    with UPSPatch(path) as detached, UPSPatch(path, BytesIO(b'abcd')) as attached:
        assert detached == attached
        assert hash(detached) == hash(attached)
        assert len({detached, attached}) == 1


def test_seek_requires_source(tmp_path: Path) -> None:
    '''Seeking fails without an attached source and succeeds once one is attached.'''
    path = tmp_path / 'patch.ups'
    path.write_bytes(_ups_patch(b'abcd', b'xbcd', b'\x80\x19\x00'))
    with UPSPatch(path) as detached:
        with pytest.raises(OSError, match='No source file attached'):
            detached.seek(0)
        with detached.with_source(BytesIO(b'abcd')) as attached:
            assert attached.seek(1) == 1


@pytest.mark.parametrize('limits, message', (
    (PatchLimits(max_records=1), 'UPS record count'),
    (PatchLimits(max_output_size=3), 'UPS output'),
))
def test_limits(limits: PatchLimits, message: str, tmp_path: Path) -> None:
    '''Record counts and output sizes beyond the configured limits are rejected.'''
    path = tmp_path / 'patch.ups'
    path.write_bytes(_ups_patch(b'abcd', b'xbbd', b'\x80\x19\x00\x80\x01\x00'))
    with pytest.raises(InvalidPatch, match=message):
        UPSPatch(path, limits=limits)
    with UPSPatch(path, limits=PatchLimits(max_records=2, max_output_size=4)) as patch:
        assert len(patch.records) == 2


_BOUNDARY_SOURCE: Final = bytes((index * 7 + index // 251) & 0xff for index in range(0x30000))


def _boundary_target(kind: str) -> bytes:
    data = bytearray(_BOUNDARY_SOURCE)
    match kind:
        case 'end-of-block':
            data[0xfffe:0x10000] = b'XY'
        case 'start-of-block':
            data[0x10000:0x10002] = b'XY'
        case 'across-blocks':
            data[0xfff0:0x10010] = bytes(range(0x20))
        case 'rle-across-blocks':
            # Varied changed bytes followed by a run long enough to be split into an RLE record.
            data[0xffe8:0xfff8] = bytes(byte ^ 0xff for byte in data[0xffe8:0xfff8])
            data[0xfff8:0x10010] = bytes((0x100 - 0x7,)) * 0x18
        case 'long':
            # Exactly two maximum-size IPS records of changed bytes.
            data[0x8000:0x8000 + 0x1fffe] = bytes(byte ^ 0xff for byte in data[0x8000:0x8000 + 0x1fffe])
        case 'grown':
            data[-2:] = bytes(byte ^ 0xff for byte in data[-2:])
            data += b'tail' * 0x100
        case 'scattered':
            for offset in (0x100, 0x10000, 0x2ff00):
                data[offset] ^= 0xff
            data += b'tail' * 0x100
    return bytes(data)


@pytest.mark.parametrize('kind', ('end-of-block', 'start-of-block', 'across-blocks', 'rle-across-blocks', 'long', 'grown', 'scattered'))
def test_generate_across_blocks(kind: str, tmp_path: Path) -> None:
    '''Generated patches MUST reproduce changes that touch or cross the generator's block boundaries.'''
    target = _boundary_target(kind)
    path = tmp_path / 'boundary.ups'
    path.write_bytes(UPSPatch.generate(BytesIO(_BOUNDARY_SOURCE), BytesIO(target)))
    output = tmp_path / 'output'

    with UPSPatch(path) as patch, output.open('w+b') as destination:
        patch.apply(BytesIO(_BOUNDARY_SOURCE), cast('RWBinaryFile', destination))

    assert output.read_bytes() == target


def test_info_counts_records(tmp_path: Path) -> None:
    '''Patch information MUST report the number of records instead of listing each record.'''
    source = b'A' * 64
    target = b'A' * 8 + b'B' + b'A' * 31 + b'C' + b'A' * 23
    path = tmp_path / 'patch.ups'
    path.write_bytes(UPSPatch.generate(BytesIO(source), BytesIO(target)))

    with UPSPatch(path) as patch:
        assert len(patch.records) == 2
        assert patch.info['records'] == 2


def test_record_range_and_info() -> None:
    from frit.core.file.patch.ups import UPSRecord
    record = UPSRecord(offset=7, rdo=3, data=b'abc')
    assert record.range == range(7, 11)
    assert record.info == {'absolute_offset': 7, 'relative_offset': 3}


@pytest.mark.parametrize('kind', ('across-blocks', 'long', 'grown', 'scattered'))
def test_apply_writes_single_pass(kind: str, tmp_path: Path) -> None:
    '''Applying to a separate target MUST write it once, front to back.'''
    target = _boundary_target(kind)
    path = tmp_path / 'single-pass.ups'
    path.write_bytes(UPSPatch.generate(BytesIO(_BOUNDARY_SOURCE), BytesIO(target)))
    output = SequentialWriteStream()

    with UPSPatch(path) as patch:
        patch.apply(BytesIO(_BOUNDARY_SOURCE), cast('RWBinaryFile', output))

    assert output.getvalue() == target


def test_apply_empty_record(tmp_path: Path) -> None:
    '''A record with no data MUST leave the output unchanged.'''
    path = tmp_path / 'empty.ups'
    # An offset of zero followed directly by the record terminator.
    path.write_bytes(_ups_patch(b'abc', b'abc', b'\x80\x00'))
    output = SequentialWriteStream()

    with UPSPatch(path) as patch:
        patch.apply(BytesIO(b'abc'), cast('RWBinaryFile', output))

    assert output.getvalue() == b'abc'
