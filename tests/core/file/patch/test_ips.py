# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.patch.ips'''

from typing import TYPE_CHECKING, Final, cast
lazy from io import BytesIO

import pytest

from frit.core.file.patch.base import PatchLimits
from frit.core.file.patch.exceptions import InvalidPatch, InvalidSource, InvalidTarget
from frit.core.file.patch.ips import IPSPatch, IPSRecord, IPSRLERecord, _avoid_eof_marker, _select_variant
lazy import frit.core.file.patch.util as patch_util

lazy from frit.core.file import open_file
lazy from frit.core.file.patch.bps import BPSPatch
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
def test_generate_rejects_shrink_without_truncate(target: bytes) -> None:
    '''Shrinking without the truncate flag MUST fail before changing either stream cursor.'''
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


def _apply_records(data: bytes, records: list[IPSRecord | IPSRLERecord]) -> bytes:
    '''Apply records in order as described by https://zerosoft.zophar.net/ips.php.'''
    result = bytearray(data)
    for record in records:
        end = record.offset + len(record.data)
        result.extend(bytes(max(0, end - len(result))))
        result[record.offset:end] = record.data
    return bytes(result)


@pytest.mark.parametrize('records', (
    [IPSRecord(offset=8, size=2, data=b'XY')],
    [IPSRLERecord(offset=8, rle_size=4, value=b'R')],
    [IPSRecord(offset=4, size=4, data=b'WXYZ'), IPSRecord(offset=8, size=1, data=b'Q')],
    [IPSRecord(offset=8, size=65535, data=bytes(range(256)) * 255 + b'\xff' * 255)],
))
def test_avoid_eof_marker(records: list[IPSRecord | IPSRLERecord]) -> None:
    '''No record may start at the marker offset, and the patched output MUST NOT change.'''
    source = bytes(range(16))
    target = _apply_records(source, records)
    result = _avoid_eof_marker(records, 8, BytesIO(target))
    assert all(record.offset != 8 for record in result)
    assert all(len(record.data) <= 65535 for record in result)
    assert _apply_records(source, result) == target


def test_generate_eof_offset(tmp_path: Path) -> None:
    '''A change at offset 0x454F46 MUST survive parsing, which ends at the EOF marker.'''
    offset = int.from_bytes(b'EOF')
    source = bytes(offset + 4)
    target = bytearray(source)
    target[offset - 1] = 0
    target[offset] = 1
    path = tmp_path / 'eof.ips'
    path.write_bytes(IPSPatch.generate(BytesIO(source), BytesIO(bytes(target))))
    output = tmp_path / 'output'
    with IPSPatch(path) as patch, output.open('w+b') as destination:
        assert [(record.offset, record.data) for record in patch.records] == [(offset - 1, b'\0\1')]
        patch.apply(BytesIO(source), cast('RWBinaryFile', destination))
    assert output.read_bytes() == bytes(target)


@pytest.mark.parametrize('ssz, tsz, flag, expected', (
    (16, 16, False, False),
    (16, 16, True, True),
    ((1 << 24) - 1, (1 << 24) - 1, False, False),
    (1 << 24, 1 << 24, False, True),
    ((1 << 24) - 2, (1 << 24) - 1, False, False),
    ((1 << 24) - 2, 1 << 24, False, False),
    ((1 << 24) - 2, (1 << 24) + 1, False, True),
))
def test_select_variant(ssz: int, tsz: int, flag: bool, expected: bool) -> None:
    '''IPS32 is required once source or target offsets no longer fit in 24 bits.'''
    assert _select_variant(ssz, tsz, flag) is expected


@pytest.mark.parametrize('ssz, tsz, error', (
    (1 << 32, 1 << 32, InvalidSource),
    ((1 << 32) - 1, (1 << 32) + 1, InvalidTarget),
    (16, 15, InvalidTarget),
))
def test_select_variant_rejects(ssz: int, tsz: int, error: type[Exception]) -> None:
    '''Sizes that IPS cannot represent MUST be rejected.'''
    with pytest.raises(error):
        _select_variant(ssz, tsz, False)


def test_source_too_large(tmp_path: Path) -> None:
    '''Attaching a source too large for 24-bit IPS offsets MUST raise InvalidSource.'''
    path = tmp_path / 'large.ips'
    path.write_bytes(b'PATCH' + bytes((0, 0, 0, 0, 1)) + b'X' + b'EOF')
    source = tmp_path / 'large.bin'

    with source.open('wb') as stream:
        stream.truncate(1 << 24)

    with source.open('rb') as stream:
        with pytest.raises(InvalidSource, match='too large'):
            IPSPatch(path, stream)


def test_equality_ignores_source(tmp_path: Path) -> None:
    '''Attaching sources of any size does not change patch equality or hashing.'''
    path = tmp_path / 'patch.ips'
    path.write_bytes(b'PATCH\x00\x00\x01\x00\x01xEOF')
    with IPSPatch(path) as detached, IPSPatch(path, BytesIO(b'abcd')) as attached, attached.with_source(BytesIO(b'a' * 64)) as larger:
        assert detached == attached == larger
        assert hash(detached) == hash(attached) == hash(larger)
        assert len({detached, attached, larger}) == 1


def test_seek_requires_source(tmp_path: Path) -> None:
    '''Seeking fails without an attached source and succeeds once one is attached.'''
    path = tmp_path / 'patch.ips'
    path.write_bytes(b'PATCH\x00\x00\x01\x00\x01xEOF')
    with IPSPatch(path) as detached:
        with pytest.raises(OSError, match='No source file attached'):
            detached.seek(0)
        with detached.with_source(BytesIO(b'abcd')) as attached:
            assert attached.seek(1) == 1


@pytest.mark.parametrize('limits, message', (
    (PatchLimits(max_records=1), 'IPS record count'),
    (PatchLimits(max_output_size=3), 'IPS output'),
))
def test_limits(limits: PatchLimits, message: str, tmp_path: Path) -> None:
    '''Record counts and output sizes beyond the configured limits are rejected.'''
    path = tmp_path / 'patch.ips'
    path.write_bytes(b'PATCH\x00\x00\x00\x00\x01x\x00\x00\x03\x00\x01yEOF')
    with pytest.raises(InvalidPatch, match=message):
        IPSPatch(path, limits=limits)
    with IPSPatch(path, limits=PatchLimits(max_records=2, max_output_size=4)) as patch:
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
        case 'grown-past-record':
            # Growth needing several records past the end of the source.
            data += bytes(range(256)) * 0x300
        case 'scattered':
            for offset in (0x100, 0x10000, 0x2ff00):
                data[offset] ^= 0xff
            data += b'tail' * 0x100
    return bytes(data)


@pytest.mark.parametrize('kind', (
    'end-of-block', 'start-of-block', 'across-blocks', 'rle-across-blocks', 'long', 'grown', 'grown-past-record', 'scattered',
))
def test_generate_across_blocks(kind: str, tmp_path: Path) -> None:
    '''Generated patches MUST reproduce changes that touch or cross the generator's block boundaries.'''
    target = _boundary_target(kind)
    path = tmp_path / 'boundary.ips'
    path.write_bytes(IPSPatch.generate(BytesIO(_BOUNDARY_SOURCE), BytesIO(target)))
    output = tmp_path / 'output'

    with IPSPatch(path) as patch, output.open('w+b') as destination:
        patch.apply(BytesIO(_BOUNDARY_SOURCE), cast('RWBinaryFile', destination))

    assert output.read_bytes() == target


def _records_patch(records: list[tuple[int, bytes]]) -> bytes:
    '''Build a classic IPS patch, per https://zerosoft.zophar.net/ips.php, from (offset, data) records.'''
    data = b'PATCH'
    for offset, payload in records:
        if len(payload) > 3 and payload.count(payload[0]) == len(payload):
            data += offset.to_bytes(3, 'big') + bytes(2) + len(payload).to_bytes(2, 'big') + payload[:1]
        else:
            data += offset.to_bytes(3, 'big') + len(payload).to_bytes(2, 'big') + payload
    return data + b'EOF'


def test_read_overlapping_records(tmp_path: Path) -> None:
    '''Reads MUST match full application, with later records overwriting earlier ones.'''
    source = bytes(range(256)) * 0x200
    records = [
        (0x0, b'\x11' * 0xffff),
        (0x5, b'BB'),
        (0x0, b'\x22' * 0x3),
        (0xfff0, b'tail-of-long'),
        (0x10005, b'past'),
        (0x1fff0, b'\x33' * 0x20),
        (0x8, b'C'),
    ]
    path = tmp_path / 'overlap.ips'
    path.write_bytes(_records_patch(records))
    output = tmp_path / 'output'

    with IPSPatch(path) as patch, output.open('w+b') as destination:
        patch.apply(BytesIO(source), cast('RWBinaryFile', destination))

    expected = output.read_bytes()

    with IPSPatch(path, BytesIO(source)) as patch:
        for start, size in ((0, 0x10), (0x4, 0x6), (0xfffe, 0x20), (0x10000, 0x10), (0x1ffff, 0x30), (0, len(expected))):
            patch.seek(start)
            assert patch.read(size) == expected[start:start + size]


def test_read_considers_nearby_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Reads MUST only examine records that can overlap the region read.'''
    records = [(offset, b'x') for offset in range(0, 0x80000, 0x100)]
    path = tmp_path / 'many.ips'
    path.write_bytes(_records_patch(records))
    checked: list[range] = []
    original = patch_util.range_overlap

    def counting(r1: range, r2: range) -> range | None:
        checked.append(r2)
        return original(r1, r2)

    monkeypatch.setattr(patch_util, 'range_overlap', counting)

    with IPSPatch(path, BytesIO(bytes(0x80000))) as patch:
        patch.seek(0x40000)
        assert patch.read(0x10) == b'x' + bytes(0xf)

    assert 0 < len(checked) <= 0x10000 // 0x100 + 1


def test_info_counts_records(tmp_path: Path) -> None:
    '''Patch information MUST report the number of records instead of listing each record.'''
    source = b'A' * 64
    target = b'A' * 8 + b'B' + b'A' * 31 + b'C' + b'A' * 23
    path = tmp_path / 'patch.ips'
    path.write_bytes(IPSPatch.generate(BytesIO(source), BytesIO(target)))

    with IPSPatch(path) as patch:
        assert len(patch.records) == 2
        assert patch.info['records'] == 2


def test_record_info() -> None:
    record = IPSRecord(offset=3, size=3, data=b'abc')
    rle = IPSRLERecord(offset=7, rle_size=5, value=b'A')
    assert record.info == {'type': 'Data', 'offset': 3, 'size': 3}
    assert rle.info == {'type': 'RLE Data', 'offset': 7, 'size': 5}


def test_apply_writes_single_pass(tmp_path: Path) -> None:
    '''Applying to a separate target MUST write it once, front to back, with later records overwriting earlier ones.'''
    source = bytes(range(256)) * 0x1000
    block = patch_util.APPLY_BLOCK_SIZE
    records = [
        (block - 0x10, b'A' * 0x20),
        (0x10, b'B' * 0x8),
        (block - 0x8, b'cdefghij'),
        (len(source) - 0x2, b'tail'),
    ]
    expected = bytearray(source)
    for offset, payload in records:
        expected[offset:offset + len(payload)] = payload
    path = tmp_path / 'single-pass.ips'
    path.write_bytes(_records_patch(records))
    target = SequentialWriteStream()

    with IPSPatch(path) as patch:
        patch.apply(BytesIO(source), cast('RWBinaryFile', target))

    assert target.getvalue() == bytes(expected)


def test_apply_truncates_target(tmp_path: Path) -> None:
    '''Applying to a separate target MUST replace all of its previous contents.'''
    path = tmp_path / 'truncate.ips'
    path.write_bytes(_records_patch([(0x1, b'X')]))
    target = BytesIO(b'stale data longer than the output')

    with IPSPatch(path) as patch:
        patch.apply(BytesIO(b'abcd'), cast('RWBinaryFile', target))

    assert target.getvalue() == b'aXcd'


@pytest.mark.parametrize('in_place', (False, True))
def test_apply_rejects_oversized_source(in_place: bool, tmp_path: Path) -> None:
    path = tmp_path / 'patch.ips'
    path.write_bytes(IPSPatch.generate(BytesIO(b'A'), BytesIO(b'B')))
    original = bytes(1 << 24)
    source = BytesIO(original)
    target = source if in_place else BytesIO(b'original target')
    source.seek(2)
    target.seek(2)
    with IPSPatch(path) as patch, pytest.raises(InvalidSource):
        patch.apply(cast('RWBinaryFile', source), cast('RWBinaryFile', target))

    assert source.getvalue() == original
    assert target.getvalue() == (original if in_place else b'original target')
    assert source.tell() == target.tell() == 2


@pytest.mark.parametrize('magic, marker', ((b'PATCH', b'EOF'), (b'IPS32', b'EEOF')))
@pytest.mark.parametrize('size, expected', ((0, b''), (2, b'aX')))
def test_apply_truncation_footer(magic: bytes, marker: bytes, size: int, expected: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'resize.ips'
    width = len(marker)
    record = (1).to_bytes(width, 'big') + b'\x00\x03XYZ'
    path.write_bytes(magic + record + marker + size.to_bytes(width, 'big'))
    assert IPSPatch.file_match(path) is FormatMatch.FULL_MATCH

    with IPSPatch(path, BytesIO(b'abcd')) as patch:
        assert patch.size == size
        assert patch.read() == expected
        target = BytesIO(b'stale data')
        patch.apply(BytesIO(b'abcd'), cast('RWBinaryFile', target))
        assert target.getvalue() == expected
        original = BytesIO(b'abcd')
        patch.apply(cast('RWBinaryFile', original))
        assert original.getvalue() == expected


def test_match_ips32_without_truncation_footer(tmp_path: Path) -> None:
    path = tmp_path / 'resize.ips'
    path.write_bytes(b'IPS32EEOF')
    assert IPSPatch.file_match(path) is FormatMatch.FULL_MATCH

    unrelated = tmp_path / 'raw.bin'
    unrelated.write_bytes(b'123456789')
    assert IPSPatch.file_match(unrelated) is FormatMatch.NO_MATCH


@pytest.mark.parametrize('width', (3, 5))
def test_reject_invalid_ips32_truncation_footer(width: int, tmp_path: Path) -> None:
    path = tmp_path / 'bad.bin'
    path.write_bytes(b'IPS32EEOF' + (2).to_bytes(width, 'big'))
    assert IPSPatch.file_match(path) is FormatMatch.NO_MATCH
    with pytest.raises(InvalidPatch):
        IPSPatch(path)


def test_ips32_truncation_footer_respects_output_limit(tmp_path: Path) -> None:
    path = tmp_path / 'large.ips'
    path.write_bytes(b'IPS32EEOF\x01\x00\x00\x02')
    with pytest.raises(InvalidPatch, match='IPS output'):
        IPSPatch(path, limits=PatchLimits(max_output_size=0x0100_0001))


@pytest.mark.parametrize('ips32, magic, marker', ((False, b'PATCH', b'EOF'), (True, b'IPS32', b'EEOF')))
@pytest.mark.parametrize('target', (b'', b'ab', b'aX'))
def test_generate_truncation_footer(ips32: bool, magic: bytes, marker: bytes, target: bytes, tmp_path: Path) -> None:
    source = b'abcd'
    with pytest.raises(InvalidTarget):
        IPSPatch.generate(BytesIO(source), BytesIO(target), {'ips32': ips32})

    data = IPSPatch.generate(BytesIO(source), BytesIO(target), {'ips32': ips32, 'truncate': True})
    width = len(marker)
    record = (1).to_bytes(width, 'big') + b'\x00\x01X' if target == b'aX' else b''
    assert data == magic + record + marker + len(target).to_bytes(width, 'big')

    path = tmp_path / 'generated.ips'
    path.write_bytes(data)
    with IPSPatch(path, BytesIO(source)) as patch:
        assert patch.read() == target


@pytest.mark.parametrize('target', (b'abXY', b'abXYef'))
def test_truncate_flag_preserves_nonshrinking_patches(target: bytes) -> None:
    expected = IPSPatch.generate(BytesIO(b'abcd'), BytesIO(target))
    assert IPSPatch.generate(BytesIO(b'abcd'), BytesIO(target), {'truncate': True}) == expected


@pytest.mark.parametrize('payload', (
    b'BAD!!EOF',
    b'PATCH\x00\x00',
    b'PATCH\x00\x00\x01\x00\x00\x00',
    b'PATCHEOF\x01',
))
def test_invalid_ips_payloads_rejected(tmp_path: Path, payload: bytes) -> None:
    '''Invalid IPS magic, truncated records, truncated RLE records, and bad footers MUST raise InvalidPatch.'''
    from frit.core.file.patch.exceptions import InvalidPatch

    path = tmp_path / 'bad.ips'
    path.write_bytes(payload)
    with pytest.raises(InvalidPatch):
        with IPSPatch(path):
            pass

