# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.patch.ppf'''

from typing import TYPE_CHECKING, cast
lazy from io import BytesIO

import pytest

lazy from frit.core.file import open_file
lazy from frit.core.file.patch import REGISTRY, get_autopatches, load_patch
lazy from frit.core.file.patch.base import PatchLimits, _Snapshot
lazy from frit.core.file.patch.exceptions import InvalidPatch, InvalidSource
lazy from frit.core.file.patch.ppf import PPFImageType, PPFPatch, PPFVersion
lazy from frit.core.file.patch.util import APPLY_BLOCK_SIZE
lazy from frit.core.file.tempfile import SpooledCompressedTempFile
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import SequentialWriteStream

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.types.file import RWBinaryFile


def _build_ppf1(
    records: tuple[tuple[int, bytes], ...],
    *,
    description: bytes = b'PPF 1.0 test'.ljust(50, b' '),
) -> bytes:
    out = bytearray(b'PPF10\x00')
    out += description
    for offset, data in records:
        out += offset.to_bytes(4, 'little')
        out += bytes((len(data),))
        out += data
    return bytes(out)


def _build_ppf2(
    records: tuple[tuple[int, bytes], ...],
    *,
    expected_size: int,
    block_check: bytes,
    description: bytes = b'PPF 2.0 test\x00'.ljust(50, b'\x00'),
    file_id_diz: bytes | None = None,
) -> bytes:
    out = bytearray(b'PPF20\x01')
    out += description
    out += expected_size.to_bytes(4, 'little')
    out += block_check
    for offset, data in records:
        out += offset.to_bytes(4, 'little')
        out += bytes((len(data),))
        out += data
    if file_id_diz is not None:
        out += b'@BEGIN_FILE_ID.DIZ'
        out += file_id_diz
        out += b'@END_FILE_ID.DIZ'
        out += len(file_id_diz).to_bytes(4, 'little')
    return bytes(out)


def _build_ppf3(
    records: tuple[tuple[int, bytes, bytes], ...],
    *,
    description: bytes = b'PPF 3.0 test'.ljust(50, b' '),
    image_type: int = 0,
    block_check: bytes | None = None,
    undo: bool = False,
    file_id_diz: bytes | None = None,
) -> bytes:
    out = bytearray(b'PPF30\x02')
    out += description
    out += bytes((image_type, 1 if block_check is not None else 0, 1 if undo else 0, 0))
    if block_check is not None:
        out += block_check
    for offset, data, undo_data in records:
        out += offset.to_bytes(8, 'little')
        out += bytes((len(data),))
        out += data
        if undo:
            out += undo_data
    if file_id_diz is not None:
        out += b'@BEGIN_FILE_ID.DIZ'
        out += file_id_diz
        out += b'@END_FILE_ID.DIZ'
        out += len(file_id_diz).to_bytes(4, 'little')
    return bytes(out)


@pytest.mark.parametrize(('format_id', 'data'), (
    ('ppf-1', _build_ppf1(((0, b'B'),))),
    ('ppf-2', _build_ppf2(((0, b'B'),), expected_size=0xa000, block_check=bytes(0x400))),
    ('ppf-3', _build_ppf3(((0, b'B', b''),))),
))
def test_ppf_version_detection_and_loading(format_id: str, data: bytes, tmp_path: Path) -> None:
    '''Each version detects independently and the compound ID selects the matching reader.'''
    path = tmp_path / 'game.ppf'
    path.write_bytes(data)
    expected = REGISTRY[format_id]
    compound = REGISTRY['ppf']
    assert compound.file_match(path) == FormatMatch.FULL_MATCH
    assert REGISTRY.detect_format(path) == [(expected, FormatMatch.FULL_MATCH)]
    assert REGISTRY.detect_format(path, formats=('ppf',)) == [(expected, FormatMatch.FULL_MATCH)]
    assert REGISTRY.detect_format(path, skip_formats=('ppf',)) == []
    assert REGISTRY.detect_format(path, skip_formats=(format_id,)) == []

    for other_id in ('ppf-1', 'ppf-2', 'ppf-3'):
        if other_id != format_id:
            assert REGISTRY[other_id].file_match(path) == FormatMatch.BAD_STRUCTURE
            with pytest.raises(InvalidPatch):
                load_patch(path, REGISTRY[other_id])

    with open_file(path) as info, load_patch(info, compound) as patch:
        assert type(patch) is expected
        assert patch.META.id == format_id

    rom = tmp_path / 'game.sfc'
    rom.write_bytes(bytes(0xa000))
    assert get_autopatches(rom, ('ppf',)) == ()
    assert get_autopatches(rom, (format_id,)) == ()
    assert get_autopatches(rom, tuple(x for x in ('ppf-1', 'ppf-2', 'ppf-3') if x != format_id)) == (path,)
    with open_file(rom, autopatch=True) as info:
        assert info.file.read(1) == b'B'
        assert tuple(type(patch) for patch in info.patches) == (expected,)


def test_ppf_compound_rejects_unknown_header(tmp_path: Path) -> None:
    '''The expected extension alone does not select a PPF reader.'''
    path = tmp_path / 'bad.ppf'
    path.write_bytes(b'PPF30\x01')
    compound = REGISTRY['ppf']
    assert compound.file_match(path) == FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidPatch):
        load_patch(path, compound)


def test_ppf1_apply_and_read(tmp_path: Path) -> None:
    '''PPF 1.0 patches apply records in order, support zero-length no-ops, and extend past EOF.'''
    patch_path = tmp_path / 'test.ppf'
    patch_path.write_bytes(_build_ppf1((
        (2, b'XY'),
        (3, b'Z'),
        (5, b''),
        (10, b'END'),
    )))
    source_data = b'01234567'

    with PPFPatch(patch_path) as patch:
        assert patch.version == PPFVersion.PPF1
        assert patch.description == 'PPF 1.0 test'
        assert patch.expected_size is None
        assert patch.image_type is None
        assert not patch.has_block_check
        assert not patch.has_undo
        assert patch.file_id_diz is None
        assert patch.size is None
        assert not patch.verify()
        assert patch.verify(BytesIO(source_data))
        assert len(patch.records) == 4
        assert patch.records[0].size == 2
        assert patch.records[0].data == b'XY'
        assert patch.records[0].info == {'type': 'Data', 'offset': 2, 'size': 2}
        assert patch.info == {
            'name': str(patch_path),
            'format': 'PPF 1.0 Patch',
            'patched_file_size': None,
            'version': 1,
            'description': 'PPF 1.0 test',
            'records': 4,
            'has_block_check': False,
            'has_undo': False,
        }

        with SpooledCompressedTempFile() as target:
            patch.apply(BytesIO(source_data), target)
            target.seek(0)
            expected = b'01XZ4567\x00\x00END'
            assert target.read() == expected

        with SpooledCompressedTempFile() as in_place:
            in_place.write(source_data)
            in_place.seek(0)
            patch.apply(in_place)
            in_place.seek(0)
            assert in_place.read() == expected

        with patch.with_source(BytesIO(source_data)) as bound:
            assert bound.size == len(expected)
            assert bound.read() == expected
            bound.seek(1)
            assert bound.read(4) == b'1XZ4'
            bound.seek(8)
            assert bound.read(5) == b'\x00\x00END'
            # Read starting near but after a 1-byte record so bisect includes a non-overlapping record.
            bound.seek(5)
            assert bound.read(3) == b'567'


def test_ppf2_verification_and_diz(tmp_path: Path) -> None:
    '''PPF 2.0 validates source size, BIN block check at 0x9320, and FILE_ID.DIZ.'''
    source = bytearray(0xa000)
    source[0x9320:0x9720] = bytes(x & 0xff for x in range(0x400))
    block = bytes(source[0x9320:0x9720])

    patch_path = tmp_path / 'v2.ppf'
    patch_path.write_bytes(_build_ppf2(
        ((0x10, b'HELLO'),),
        expected_size=len(source),
        block_check=block,
        file_id_diz=b'Test DIZ',
    ))

    with PPFPatch(patch_path) as patch:
        assert patch.version == PPFVersion.PPF2
        assert patch.description == 'PPF 2.0 test'
        assert patch.expected_size == len(source)
        assert patch.has_block_check
        assert patch.file_id_diz == 'Test DIZ'
        assert patch.size == len(source)
        assert patch.info['expected_source_size'] == len(source)
        assert patch.info['file_id_diz'] == 'Test DIZ'

        assert patch.verify(BytesIO(source))
        assert not patch.verify(BytesIO(source[:-1]))

        bad_block = bytearray(source)
        bad_block[0x9320] ^= 0xff
        assert not patch.verify(BytesIO(bad_block))

        with SpooledCompressedTempFile() as empty_target:
            with pytest.raises(InvalidSource):
                patch.apply(BytesIO(bad_block), empty_target)

        with SpooledCompressedTempFile() as bad_in_place:
            bad_in_place.write(bytes(bad_block))
            bad_in_place.seek(0)
            with pytest.raises(InvalidSource):
                patch.apply(bad_in_place)

        with pytest.raises(InvalidSource):
            PPFPatch(patch_path, BytesIO(bad_block))

        with SpooledCompressedTempFile() as target:
            patch.apply(BytesIO(source), target)
            target.seek(0)
            assert target.read()[0x10:0x15] == b'HELLO'

    # Short source smaller than 0x9320 + 0x400 fails block check even if expected_size matches.
    short_src = b'A' * 0x100
    short_ppf = tmp_path / 'v2_short.ppf'
    short_ppf.write_bytes(_build_ppf2((), expected_size=len(short_src), block_check=b'\x00' * 0x400))
    with PPFPatch(short_ppf) as patch:
        assert not patch.verify(BytesIO(short_src))


def test_ppf3_variants_and_undo(tmp_path: Path) -> None:
    '''PPF 3.0 supports BIN/GI block checks, optional block check, 64-bit offsets, and undo data.'''
    gi_source = bytearray(0x9000)
    gi_source[0x80a0:0x84a0] = b'\xaa' * 0x400
    gi_block = bytes(gi_source[0x80a0:0x84a0])

    gi_ppf = tmp_path / 'gi.ppf'
    gi_ppf.write_bytes(_build_ppf3(
        ((0x20, b'PATCHED', b'ORIGINA'),),
        image_type=1,
        block_check=gi_block,
        undo=True,
        file_id_diz=b'GI DIZ',
    ))

    with PPFPatch(gi_ppf, BytesIO(gi_source)) as patch:
        assert patch.version == PPFVersion.PPF3
        assert patch.image_type == PPFImageType.GI
        assert patch.has_block_check
        assert patch.has_undo
        assert patch.file_id_diz == 'GI DIZ'
        assert patch.info['image_type'] == 'GI'
        assert patch.verify()
        patch.seek(0x20)
        assert patch.read(7) == b'PATCHED'

        bad_gi = bytearray(gi_source)
        bad_gi[0x80a0] = 0x00
        assert not patch.verify(BytesIO(bad_gi))

    # PPF 3.0 BIN without block check and without undo.
    bin_ppf = tmp_path / 'bin_nobc.ppf'
    bin_ppf.write_bytes(_build_ppf3(
        ((0, b'AB', b''),),
        image_type=0,
        block_check=None,
        undo=False,
    ))
    with PPFPatch(bin_ppf, BytesIO(b'0123')) as patch:
        assert patch.image_type == PPFImageType.BIN
        assert not patch.has_block_check
        assert not patch.has_undo
        assert patch.info['image_type'] == 'BIN'
        assert patch.verify()
        assert patch.read() == b'AB23'


def test_ppf_diz_false_positives_and_limits(tmp_path: Path) -> None:
    '''Malformed FILE_ID.DIZ markers are ignored; oversized DIZ or records respect PatchLimits.'''
    # Has @END_FILE_ID.DIZ at tail, but @BEGIN_FILE_ID.DIZ is missing.
    fake_tail = b'@BEGIN_WRONG_TAG!!' + b'ABCD' + b'@END_FILE_ID.DIZ' + (4).to_bytes(4, 'little')
    raw = bytearray(_build_ppf2((), expected_size=0, block_check=b'\x00' * 0x400))
    # Append valid record whose bytes happen to end with @END_FILE_ID.DIZ + 4-byte length.
    raw += (0).to_bytes(4, 'little') + bytes((len(fake_tail),)) + fake_tail
    p1 = tmp_path / 'false_diz.ppf'
    p1.write_bytes(bytes(raw))
    with PPFPatch(p1) as patch:
        assert patch.file_id_diz is None
        assert len(patch.records) == 1

    # PPF 3.0 >= 38 bytes without @END_FILE_ID.DIZ at tail.
    p_no_diz = tmp_path / 'no_diz.ppf'
    p_no_diz.write_bytes(_build_ppf3(((0, b'A' * 30, b''),)))
    with PPFPatch(p_no_diz) as patch:
        assert patch.file_id_diz is None

    # Oversized FILE_ID.DIZ rejected by max_metadata_size.
    p2 = tmp_path / 'big_diz.ppf'
    p2.write_bytes(_build_ppf3((), file_id_diz=b'X' * 20))
    with pytest.raises(InvalidPatch):
        PPFPatch(p2, limits=PatchLimits(max_metadata_size=10))

    # Record count, decoded size, and output size limits.
    p3 = tmp_path / 'limits.ppf'
    p3.write_bytes(_build_ppf1(((0, b'AAAA'), (10, b'BBBB'))))
    with pytest.raises(InvalidPatch):
        PPFPatch(p3, limits=PatchLimits(max_records=1))
    with pytest.raises(InvalidPatch):
        PPFPatch(p3, limits=PatchLimits(max_decoded_size=5))
    with pytest.raises(InvalidPatch):
        PPFPatch(p3, limits=PatchLimits(max_output_size=12))
    with pytest.raises(InvalidPatch):
        PPFPatch(p3, BytesIO(b'X' * 20), limits=PatchLimits(max_output_size=15))


def test_ppf_invalid_patches(tmp_path: Path) -> None:
    '''Invalid magic, encoding, flags, and truncated records raise InvalidPatch.'''
    bad_cases = (
        b'PPF',
        b'PPF10\x01' + b' ' * 50,
        b'PPF20\x00' + b' ' * 50,
        b'PPF30\x00' + b' ' * 50,
        b'PPF40\x00' + b' ' * 50,
        b'PPF30\x02' + b' ' * 50 + b'\x02\x00\x00\x00',  # invalid image_type
        b'PPF30\x02' + b' ' * 50 + b'\x00\x02\x00\x00',  # invalid block_check_flag
        b'PPF30\x02' + b' ' * 50 + b'\x00\x00\x02\x00',  # invalid undo_flag
        _build_ppf1(((0, b'ABCD'),))[:-2],  # truncated record
    )
    for idx, data in enumerate(bad_cases):
        path = tmp_path / f'bad_{idx}.ppf'
        path.write_bytes(data)
        with pytest.raises(InvalidPatch):
            PPFPatch(path)

    with pytest.raises(InvalidPatch):
        PPFPatch(_Snapshot(stream=BytesIO(b'NOTPPF'), size=6, name='bad', path=tmp_path / 'bad.ppf'))


def test_ppf_match_format_and_equality(tmp_path: Path) -> None:
    '''_match_format handles Path and FileObjectInfo; equality and hashing ignore attached source.'''
    data = _build_ppf1(((0, b'A'),))
    ppf_path = tmp_path / 'a.ppf'
    other_path = tmp_path / 'a.bin'
    bad_ppf = tmp_path / 'bad.ppf'
    bad_other = tmp_path / 'bad.bin'
    ppf_path.write_bytes(data)
    other_path.write_bytes(data)
    bad_ppf.write_bytes(b'NOTPPF')
    bad_other.write_bytes(b'NOTPPF')

    assert PPFPatch._match_format(ppf_path) == FormatMatch.FULL_MATCH
    assert PPFPatch._match_format(other_path) == FormatMatch.STRUCTURE_MATCH
    assert PPFPatch._match_format(ppf_path, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH
    assert PPFPatch._match_format(bad_ppf) == FormatMatch.BAD_STRUCTURE
    assert PPFPatch._match_format(bad_other) == FormatMatch.NO_MATCH

    with open_file(ppf_path) as info:
        assert PPFPatch._match_format(info) == FormatMatch.FULL_MATCH

    with PPFPatch(ppf_path, BytesIO(b'X')) as p1, PPFPatch(ppf_path, BytesIO(b'Y')) as p2:
        assert p1 == p2
        assert hash(p1) == hash(p2)
        assert p1 != 'not a patch'


def test_apply_writes_single_pass(tmp_path: Path) -> None:
    '''Applying to a separate target MUST write it once, front to back, with later records overwriting earlier ones.'''
    source = bytes(range(256)) * 0x1000
    records = (
        (APPLY_BLOCK_SIZE - 0x10, b'A' * 0x20),
        (0x10, b'B' * 0x8),
        (APPLY_BLOCK_SIZE - 0x8, b'cdefghij'),
        (len(source) - 0x2, b'tail'),
    )
    expected = bytearray(source)
    for offset, payload in records:
        expected[offset:offset + len(payload)] = payload
    path = tmp_path / 'single-pass.ppf'
    path.write_bytes(_build_ppf1(records))
    target = SequentialWriteStream()

    with PPFPatch(path) as patch:
        patch.apply(BytesIO(source), cast('RWBinaryFile', target))

    assert target.getvalue() == bytes(expected)


def test_apply_truncates_target(tmp_path: Path) -> None:
    '''Applying to a separate target MUST replace all of its previous contents.'''
    path = tmp_path / 'truncate.ppf'
    path.write_bytes(_build_ppf1(((0x1, b'X'),)))
    target = BytesIO(b'stale data longer than the output')

    with PPFPatch(path) as patch:
        patch.apply(BytesIO(b'abcd'), cast('RWBinaryFile', target))

    assert target.getvalue() == b'aXcd'
