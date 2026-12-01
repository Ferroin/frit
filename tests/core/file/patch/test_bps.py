# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.patch.bps'''

from hashlib import shake_256
from io import BytesIO
from typing import TYPE_CHECKING, cast
lazy import zlib

lazy from unittest.mock import patch

import pytest

from frit.core.file.patch.base import PatchLimits
from frit.core.file.patch.bps import BPSAction, BPSActionID, BPSPatch
from frit.core.types.format import FormatMatch
lazy import frit.core.file.patch.bps as bps

lazy from frit.core.file import open_file
lazy from frit.core.file.patch.exceptions import ApplyFailed, InvalidPatch, InvalidSource

if TYPE_CHECKING:
    from collections.abc import Callable
    from gzip import GzipFile
    from pathlib import Path
    from typing import Final

    from frit.core.types.file import RWBinaryFile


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


def test_generate_batches_contiguous_reads() -> None:
    '''Indexing a matched range MUST use bounded bulk reads for its seeds.'''
    class CountReads(BoundedReader):
        __slots__ = ('reads',)

        def __init__(self: CountReads, data: bytes) -> None:
            super().__init__(data)
            self.reads = 0

        def read(self: CountReads, size: int | None = -1, /) -> bytes:
            self.reads += 1
            return super().read(size)

    data = shake_256(b'bps batching').digest(256 * 1024)
    modified = data + b'!'
    source, target = CountReads(data), CountReads(modified)
    actions = encode_number((len(data) - 1) << 2) + encode_number(BPSActionID.TARGET_READ) + b'!'
    assert BPSPatch.generate(source, target) == synthetic_patch(data, modified, actions)
    assert source.reads < 100
    assert target.reads < 30


@pytest.mark.parametrize('short_reads', (False, True))
def test_generate_indexes_seeds_across_batch_boundary(short_reads: bool) -> None:
    '''A later copy MUST find seeds that straddle a batch boundary.'''
    class ShortBlockReader(BoundedReader):
        __slots__ = ()

        def read(self: ShortBlockReader, size: int | None = -1, /) -> bytes:
            return super().read(4096 if size == 65536 else size)

    source = shake_256(b'bps seed boundary').digest(65544)
    start = 65533
    copied = source[start:]
    target = source + copied
    actions = (
        encode_number((len(source) - 1) << 2)
        + encode_number(((len(copied) - 1) << 2) | BPSActionID.TARGET_COPY)
        + encode_number(start << 1)
    )
    target_reader = ShortBlockReader(target) if short_reads else BoundedReader(target)
    assert BPSPatch.generate(BoundedReader(source), target_reader) == synthetic_patch(source, target, actions)


@pytest.mark.parametrize('original, modified', (
    (b'abcdefgh01234567', b'abcdefghB1234567'),
    (b'abcdefgh01234567abcdefgh', b'abcdefgh01234567!'),
))
def test_generate_prunes_candidates_without_changing_patch(original: bytes, modified: bytes) -> None:
    '''Pruning MUST preserve action order, offsets, and checksums.'''
    with patch.object(bps, '_match_length', wraps=bps._match_length) as match_length:
        expected = BPSPatch.generate(BytesIO(original), BytesIO(modified))
        default_calls = match_length.call_count
        match_length.reset_mock()
        assert BPSPatch.generate(BytesIO(original), BytesIO(modified), {'prune-candidates': False}) == expected
        assert match_length.call_count == default_calls
        match_length.reset_mock()
        assert BPSPatch.generate(BytesIO(original), BytesIO(modified), {'prune-candidates': True}) == expected
        assert match_length.call_count < default_calls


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


def encode_number(value: int) -> bytes:
    '''Encode a number using the algorithm in the external BPS specification.

       https://floating.muncher.se/byuu/bps/bps_spec.html#Variable-length%20number%20encoding
       This intentionally does not use frit's structures or generator.'''
    result = bytearray()
    while True:
        low = value & 0x7f
        value >>= 7
        if value == 0:
            result.append(0x80 | low)
            return bytes(result)
        result.append(low)
        value -= 1


def synthetic_patch(source: bytes, target: bytes, actions: bytes, metadata: bytes = b'') -> bytes:
    '''Build synthetic wire data from the external specification, with caller-supplied actions.'''
    data = b'BPS1' + encode_number(len(source)) + encode_number(len(target)) + encode_number(len(metadata)) + metadata + actions
    data += zlib.crc32(source).to_bytes(4, 'little') + zlib.crc32(target).to_bytes(4, 'little')
    return data + zlib.crc32(data).to_bytes(4, 'little')


def test_metadata_stops_at_checksum_trailer(tmp_path: Path) -> None:
    '''BPS metadata MUST fit within the body.'''
    path = tmp_path / 'metadata.bps'
    data = b'BPS1\x80\x80\x82x' + bytes(8)
    path.write_bytes(data + zlib.crc32(data).to_bytes(4, 'little'))
    with pytest.raises(InvalidPatch, match='Invalid BPS header'):
        BPSPatch(path)

    path.write_bytes(synthetic_patch(b'', b'', b'', metadata=b'x'))
    with BPSPatch(path) as patch:
        assert patch.metadata == b'x'

def test_parse_actions_and_info(tmp_path: Path) -> None:
    '''Decode all four specified wire actions, metadata, and exposed information.'''
    source, target = b'abcdef', b'abXYefXY'
    metadata = b'm' * 130
    data = synthetic_patch(source, target, b'\x84\x85XY\x86\x88\x87\x84', metadata)
    path = tmp_path / 'actions.bps'
    path.write_bytes(data)
    with BPSPatch(path, BytesIO(source)) as patch:
        assert patch.actions == (
            BPSAction(id=BPSActionID.SOURCE_READ, length=2),
            BPSAction(id=BPSActionID.TARGET_READ, length=2, data=b'XY'),
            BPSAction(id=BPSActionID.SOURCE_COPY, length=2, rdo=4),
            BPSAction(id=BPSActionID.TARGET_COPY, length=2, rdo=2),
        )
        assert patch.metadata == metadata
        assert patch.info == {
            'name': str(path),
            'format': 'BPS Patch',
            'patched_file_size': len(target),
            'input': {'size': len(source), 'checksum': zlib.crc32(source)},
            'output': {'size': len(target), 'checksum': zlib.crc32(target)},
            'patch_checksum': zlib.crc32(data[:-4]),
            'actions': 4,
        }
        assert patch.read() == target


@pytest.mark.parametrize('source, valid, message', (
    (b'abc', True, ''),
    (b'ab', False, 'size mismatch'),
    (b'xyz', False, 'checksum mismatch'),
))
def test_source_validation(source: bytes, valid: bool, message: str, tmp_path: Path) -> None:
    '''Validate attached and explicitly supplied sources by size and checksum.'''
    path = tmp_path / 'source.bps'
    path.write_bytes(synthetic_patch(b'abc', b'abc', b'\x88'))
    with BPSPatch(path) as patch:
        assert patch.verify() is False
        assert patch.verify(BytesIO(source)) is valid
        if not valid:
            with (tmp_path / 'output').open('w+b') as output:
                with pytest.raises(InvalidSource):
                    patch.apply(BytesIO(source), cast('RWBinaryFile', output))
    if valid:
        with BPSPatch(path, BytesIO(source)) as patch:
            assert patch.verify()
    else:
        with pytest.raises(InvalidSource, match=message):
            BPSPatch(path, BytesIO(source))


@pytest.mark.parametrize('suffix, corruption, expected', (
    ('.bps', 'none', FormatMatch.FULL_MATCH),
    ('.bin', 'none', FormatMatch.STRUCTURE_MATCH),
    ('.bps', 'short', FormatMatch.BAD_STRUCTURE),
    ('.bps', 'magic', FormatMatch.BAD_STRUCTURE),
    ('.bin', 'checksum', FormatMatch.NO_MATCH),
))
@pytest.mark.parametrize('file_info', (False, True))
def test_format_detection(suffix: str, corruption: str, expected: FormatMatch, file_info: bool, tmp_path: Path) -> None:
    '''Detect structure, extension, short files, and corruption through both file APIs.'''
    data = synthetic_patch(b'', b'', b'')
    if corruption == 'short':
        data = data[:18]
    elif corruption == 'magic':
        data = b'BAD!' + data[4:-4]
        data += zlib.crc32(data).to_bytes(4, 'little')
    elif corruption == 'checksum':
        data = data[:-1] + bytes((data[-1] ^ 0xff,))
    path = tmp_path / f'patch{suffix}'
    path.write_bytes(data)
    file = open_file(path) if file_info else path
    assert BPSPatch.file_match(file) == expected
    if expected <= FormatMatch.NO_MATCH:
        with pytest.raises(InvalidPatch):
            BPSPatch(path)


@pytest.mark.parametrize('data', (
    b'PATCH' + bytes(0x20) + b'EOF',
    b'UPS1' + bytes((0x80, 0x80)) + bytes(0x20),
    b'BPS1' + bytes(0x20),
    b'BPS1' + b'\xff' * 0x20,
))
@pytest.mark.parametrize('file_info', (False, True))
def test_format_detection_malformed_header(data: bytes, file_info: bool, tmp_path: Path) -> None:
    '''Non-BPS data and malformed BPS headers are rejected without raising.'''
    path = tmp_path / 'patch.bps'
    path.write_bytes(data)
    file = open_file(path) if file_info else path
    assert BPSPatch.file_match(file) == FormatMatch.BAD_STRUCTURE


def test_format_detection_restores_position(tmp_path: Path) -> None:
    '''Matching a FileObjectInfo reads from the start and restores the stream position.'''
    path = tmp_path / 'patch.bps'
    path.write_bytes(synthetic_patch(b'', b'', b''))
    info = open_file(path)
    info.file.seek(5)
    assert BPSPatch.file_match(info) == FormatMatch.FULL_MATCH
    assert info.file.tell() == 5


def test_equality_and_hash(tmp_path: Path) -> None:
    '''Equivalent parsed patches compare and hash equally, independent of their paths and attached sources.'''
    path = tmp_path / 'one.bps'
    other = tmp_path / 'two.bps'
    data = synthetic_patch(b'abc', b'abc', b'\x88')
    path.write_bytes(data)
    other.write_bytes(data)
    with BPSPatch(path) as first, BPSPatch(other) as second, BPSPatch(path, BytesIO(b'abc')) as attached:
        assert first == second
        assert hash(first) == hash(second)
        assert first != object()
        assert first == attached
        assert hash(first) == hash(attached)
        assert len({first, second, attached}) == 1
        assert len({first, second}) == 1
    other.write_bytes(synthetic_patch(b'abc', b'xyz', b'\x89xyz'))
    with BPSPatch(path) as first, BPSPatch(other) as second:
        assert first != second


@pytest.mark.parametrize('literal, length', (
    (b'a', 10),
    (b'abc', 4),
    (b'abc', 8),
    (b'abc', 2),
    (b'abc' * 22000, 5),
    (b'abc' * 22000, 66004),
))
def test_overlapping_target_copy(literal: bytes, length: int, tmp_path: Path) -> None:
    '''Target copies reuse buffered or flushed data, including overlapping periodic expansion.'''
    copied = (literal * ((length + len(literal) - 1) // len(literal)))[:length]
    target = literal + copied
    actions = encode_number(((len(literal) - 1) << 2) | 1) + literal
    actions += encode_number(((length - 1) << 2) | 3) + b'\x80'
    path = tmp_path / 'copy.bps'
    path.write_bytes(synthetic_patch(b'', target, actions))
    with BPSPatch(path) as patch, (tmp_path / 'output').open('w+b') as output:
        patch.apply(BytesIO(), cast('RWBinaryFile', output))
        assert output.read() == target


@pytest.mark.parametrize('target, actions', (
    (b'a', b'\x83\x80'),
    (b'a', b'\x81b'),
))
def test_apply_invalid_output(target: bytes, actions: bytes, tmp_path: Path) -> None:
    '''Reject unavailable target-copy data and mismatched output sizes or checksums.'''
    path = tmp_path / 'invalid-output.bps'
    path.write_bytes(synthetic_patch(b'', target, actions))
    with BPSPatch(path) as patch, (tmp_path / 'output').open('w+b') as output:
        with pytest.raises(ApplyFailed):
            patch.apply(BytesIO(), cast('RWBinaryFile', output))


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


def test_file_info_position_independent(tmp_path: Path) -> None:
    '''Matching and parsing a FileObjectInfo positioned at EOF use the complete patch.'''
    path = tmp_path / 'patch.bps'
    path.write_bytes(BPSPatch.generate(BytesIO(b'A' * 16), BytesIO(b'B' * 16)))
    info = open_file(path)
    end = info.file.seek(0, 2)
    assert BPSPatch.file_match(info) == FormatMatch.FULL_MATCH
    assert info.file.tell() == end
    with BPSPatch(info) as patch, BPSPatch(path) as expected:
        assert patch == expected


@pytest.mark.parametrize('target, actions, message', (
    (b'a', b'\x85ab', 'exceed declared output'),
    (b'a', b'\x81a' + encode_number(((1 << 40) - 1) << 2 | 3) + b'\x80', 'exceed declared output'),
    (b'ab', b'\x81a', 'do not match declared output'),
    (b'abc', b'\x89ab', 'Truncated'),
    (b'a', b'\x00\x00', 'Invalid BPS action'),
    (b'ab', b'\x81a\x83\x00', 'Invalid BPS relative offset'),
))
def test_parse_rejects_actions(target: bytes, actions: bytes, message: str, tmp_path: Path) -> None:
    '''Actions MUST produce exactly the declared output size, before any output is written.'''
    path = tmp_path / 'invalid-actions.bps'
    path.write_bytes(synthetic_patch(b'', target, actions))
    with pytest.raises(InvalidPatch, match=message):
        BPSPatch(path)


def test_parse_rejects_header(tmp_path: Path) -> None:
    '''Malformed header integers MUST raise InvalidPatch.'''
    path = tmp_path / 'header.bps'
    data = b'BPS1' + bytes(16)
    path.write_bytes(data + zlib.crc32(data).to_bytes(4, 'little'))
    with pytest.raises(InvalidPatch, match='header'):
        BPSPatch(path)


@pytest.mark.parametrize('limits, message', (
    (PatchLimits(max_patch_size=10), 'BPS patch'),
    (PatchLimits(max_output_size=2), 'BPS output'),
    (PatchLimits(max_metadata_size=1), 'BPS metadata'),
    (PatchLimits(max_records=1), 'BPS action count'),
))
def test_limits(limits: PatchLimits, message: str, tmp_path: Path) -> None:
    '''Configured resource budgets MUST be enforced, and defaults MUST accept the patch.'''
    path = tmp_path / 'limits.bps'
    path.write_bytes(synthetic_patch(b'', b'abc', b'\x85ab\x81c', b'meta'))
    with pytest.raises(InvalidPatch, match=message):
        BPSPatch(path, limits=limits)
    with BPSPatch(path, BytesIO()) as patch:
        assert patch.read() == b'abc'


def test_with_source_keeps_limits(tmp_path: Path) -> None:
    '''Reattaching a source MUST keep custom limits.'''
    path = tmp_path / 'limits.bps'
    path.write_bytes(synthetic_patch(b'', b'abc', b'\x89abc'))
    limits = PatchLimits(max_output_size=3)
    with BPSPatch(path, limits=limits) as patch, patch.with_source(BytesIO()) as attached:
        assert attached._limits is limits
        assert attached.read() == b'abc'


@pytest.mark.parametrize('literal, length', (
    (b'abc', 1024 * 1024),
    (shake_256(b'period').digest(70000), 140001),
))
def test_streamed_target_copy(literal: bytes, length: int, tmp_path: Path) -> None:
    '''Long overlapping target copies MUST repeat the available period exactly.'''
    copied = (literal * ((length + len(literal) - 1) // len(literal)))[:length]
    target = literal + copied
    actions = encode_number(((len(literal) - 1) << 2) | 1) + literal
    actions += encode_number(((length - 1) << 2) | 3) + b'\x80'
    path = tmp_path / 'copy.bps'
    path.write_bytes(synthetic_patch(b'', target, actions))
    with BPSPatch(path) as patch, (tmp_path / 'output').open('w+b') as output:
        patch.apply(BytesIO(), cast('RWBinaryFile', output))
        assert output.read() == target


@pytest.mark.parametrize('actions', (
    b'\x88',
    b'\x8a\x80',
    b'\x8a\x83',
))
def test_apply_rejects_source_access(actions: bytes, tmp_path: Path) -> None:
    '''Source reads and copies outside the source file MUST fail.'''
    path = tmp_path / 'source.bps'
    path.write_bytes(synthetic_patch(b'ab', b'abc', actions))
    with BPSPatch(path) as patch, (tmp_path / 'output').open('w+b') as output:
        with pytest.raises(ApplyFailed, match='source'):
            patch.apply(BytesIO(b'ab'), cast('RWBinaryFile', output))


def test_seek_requires_source(tmp_path: Path) -> None:
    '''Seeking fails without an attached source and succeeds once one is attached.'''
    path = tmp_path / 'patch.bps'
    path.write_bytes(synthetic_patch(b'abc', b'abc', b'\x88'))
    with BPSPatch(path) as detached:
        with pytest.raises(OSError, match='No source file attached'):
            detached.seek(0)
        with detached.with_source(BytesIO(b'abc')) as attached:
            assert attached.seek(1) == 1


@pytest.mark.parametrize('read', (False, True))
def test_negative_target_copy(read: bool, tmp_path: Path) -> None:
    '''Target copies before the start of the output MUST raise ApplyFailed, not a seek error.'''
    path = tmp_path / 'negative.bps'
    # TargetRead 'a', then TargetCopy of one byte at relative offset -2.
    path.write_bytes(synthetic_patch(b'', b'aa', b'\x81a\x83\x85'))
    with BPSPatch(path, BytesIO()) as patch, (tmp_path / 'output').open('w+b') as output:
        with pytest.raises(ApplyFailed, match='target copy'):
            if read:
                patch.read()
            else:
                patch.apply(BytesIO(), cast('RWBinaryFile', output))


@pytest.mark.parametrize('action_id', tuple(BPSActionID))
def test_action_info(action_id: BPSActionID) -> None:
    action = BPSAction(id=action_id, length=7, rdo=-3)
    expected = {'action': action_id.name, 'length': 7}
    if action_id in (BPSActionID.SOURCE_COPY, BPSActionID.TARGET_COPY):
        expected['relative_offset'] = -3
    assert action.info == expected
