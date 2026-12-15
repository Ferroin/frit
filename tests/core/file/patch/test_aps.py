# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for detecting, reading, and applying APS patches.

Layouts follow https://github.com/btimofeev/UniPatcher/wiki/APS-(N64) and
https://github.com/btimofeev/UniPatcher/wiki/APS-(GBA), with the four-byte N64 destination size of the xPSapply.txt
erratum quoted there, which RomPatcher.js also uses. Little-endian integers, CRC-16/CCITT-FALSE block checksums, and
resizing the source to the header size follow RomPatcher.js, as the specifications do not state them.
'''

from types import SimpleNamespace
from typing import TYPE_CHECKING, Final, cast
lazy from binascii import crc_hqx
lazy from io import BytesIO
lazy from pathlib import Path

import pytest

from frit.core.file.patch.aps import APSGBAFormat, APSN64Format, APSN64Record, APSN64RLERecord
lazy from frit.core.file.patch import REGISTRY, CreatablePatch, load_patch
lazy from frit.core.file.patch.base import PatchLimits, _Snapshot, observe_generation
lazy from frit.core.file.patch.exceptions import InvalidPatch, InvalidSource, InvalidTarget
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import LockCheckedStream

if TYPE_CHECKING:
    from frit.core.file import FileObjectInfo
    from frit.core.types.file import RWBinaryFile

#: The record examples from the APS (N64) specification: three bytes at 0x15f9d0, and 0x10 repetitions of 0xff there.
N64_RECORDS: Final = bytes.fromhex('d0f9150003010203') + bytes.fromhex('d0f9150000ff10')
GBA_RECORD: Final = (0x10000).to_bytes(4, 'little') + bytes(4) + bytes(0x10000)


def n64_patch(patch_type: int = 0, *, encoding: int = 0, image_format: int = 1, records: bytes = N64_RECORDS) -> bytes:
    '''Build an APS (N64) patch with a destination size of 0x400000.'''
    header = b'APS10' + bytes((patch_type, encoding)) + b'Description'.ljust(50, b' ')

    if patch_type == 1:
        header += bytes((image_format,)) + b'NXE' + bytes(range(8)) + bytes(5)

    return header + (0x400000).to_bytes(4, 'little') + records


def gba_patch(records: int = 1) -> bytes:
    '''Build an APS (GBA) patch for a 0x20000 byte source and target.'''
    return b'APS1' + (0x20000).to_bytes(4, 'little') * 2 + GBA_RECORD * records


def rw(stream: BytesIO) -> RWBinaryFile:
    return cast('RWBinaryFile', stream)


def write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


@pytest.mark.parametrize('data', (
    n64_patch(),
    n64_patch(1),
    n64_patch(1, image_format=0),
    n64_patch(records=b''),
    n64_patch(1, records=b''),
))
def test_n64_valid(data: bytes, tmp_path: Path) -> None:
    '''Valid APS (N64) patches MUST match by structure, and fully with the .aps extension.'''
    assert APSN64Format.file_match(write(tmp_path, 'patch.aps', data)) == FormatMatch.FULL_MATCH
    assert APSN64Format.file_match(write(tmp_path, 'patch.bin', data)) == FormatMatch.STRUCTURE_MATCH
    assert APSN64Format.file_match(tmp_path / 'patch.aps', ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('data', (
    n64_patch()[:0x3c],
    n64_patch(1, records=b'')[:-1],
    b'APS11' + n64_patch()[5:],
    n64_patch(2),
    n64_patch(encoding=1),
    n64_patch(1, image_format=2),
    n64_patch()[:-1],
    n64_patch() + b'\0',
    n64_patch() + bytes(5),
))
def test_n64_invalid(data: bytes, tmp_path: Path) -> None:
    '''Files that do not have the APS (N64) structure MUST NOT match, even with the .aps extension.'''
    assert APSN64Format.file_match(write(tmp_path, 'patch.aps', data)) == FormatMatch.BAD_STRUCTURE
    assert APSN64Format.file_match(write(tmp_path, 'patch.bin', data)) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('records', (0, 1, 2))
def test_gba_valid(records: int, tmp_path: Path) -> None:
    '''Valid APS (GBA) patches MUST match by structure, and fully with the .aps extension.'''
    data = gba_patch(records)
    assert APSGBAFormat.file_match(write(tmp_path, 'patch.aps', data)) == FormatMatch.FULL_MATCH
    assert APSGBAFormat.file_match(write(tmp_path, 'patch.bin', data)) == FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('data', (
    b'APS1' + bytes(7),
    b'APS2' + gba_patch()[4:],
    gba_patch()[:-1],
    gba_patch() + b'\0',
    n64_patch(),
))
def test_gba_invalid(data: bytes, tmp_path: Path) -> None:
    '''Files that do not have the APS (GBA) structure MUST NOT match, even with the .aps extension.'''
    assert APSGBAFormat.file_match(write(tmp_path, 'patch.aps', data)) == FormatMatch.BAD_STRUCTURE
    assert APSGBAFormat.file_match(write(tmp_path, 'patch.bin', data)) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('cls, data', ((APSN64Format, n64_patch(1)), (APSGBAFormat, gba_patch())))
def test_file_object_info(cls: type[APSN64Format | APSGBAFormat], data: bytes) -> None:
    '''Detection MUST read shared streams only while holding their stream_lock(), and restore their position.'''
    stream = LockCheckedStream(data)
    stream.seek(3, 2)
    info = cast('FileObjectInfo', SimpleNamespace(file=stream, path=Path('patch.aps')))
    assert cls.file_match(info) == FormatMatch.FULL_MATCH
    assert stream.tell() == len(data) + 3


@pytest.mark.parametrize('data, expected', ((n64_patch(), 'aps-n64'), (gba_patch(), 'aps-gba')))
def test_detect(data: bytes, expected: str, tmp_path: Path) -> None:
    '''Each APS variant MUST be detected as its own format, and MUST be loadable.'''
    path = write(tmp_path, 'patch.aps', data)
    detected = REGISTRY.detect_format(path)
    assert [(x.META.id, y) for x, y in detected] == [(expected, FormatMatch.FULL_MATCH)]
    assert detected[0][0].META.read

    with load_patch(path, detected[0][0]) as patch:
        assert isinstance(patch, detected[0][0])


def crc(data: bytes) -> int:
    '''CRC-16/CCITT-FALSE: polynomial 0x1021, initial value 0xffff, no reflection or final XOR.'''
    return crc_hqx(data, 0xffff)


def gba_record(offset: int, source: bytes, target: bytes) -> bytes:
    '''Build an APS (GBA) record for the 64 KiB block at offset, with bytes past either file read as zero.'''
    a = source[offset:offset + 0x10000].ljust(0x10000, b'\0')
    b = target[offset:offset + 0x10000].ljust(0x10000, b'\0')
    xor = bytes(x ^ y for x, y in zip(a, b, strict=True))
    return (
        offset.to_bytes(4, 'little') + crc(source[offset:offset + 0x10000]).to_bytes(2, 'little') +
        crc(target[offset:offset + 0x10000]).to_bytes(2, 'little') + xor
    )


def gba_build(source: bytes, target: bytes, offsets: tuple[int, ...]) -> bytes:
    header = b'APS1' + len(source).to_bytes(4, 'little') + len(target).to_bytes(4, 'little')
    return header + b''.join(gba_record(offset, source, target) for offset in offsets)


SOURCE: Final = bytes(range(256)) * 0x300


@pytest.mark.parametrize('size', (0x30000, 0x28000, 0x38000))
def test_gba_apply(size: int, tmp_path: Path) -> None:
    '''APS (GBA) patches MUST XOR the listed blocks and resize the source to the target size.'''
    target = bytearray(SOURCE[:size].ljust(size, b'\0'))
    target[0x10005] ^= 0x5a
    target[-1] = 0x77
    offsets = (0x10000, (size - 1) // 0x10000 * 0x10000)
    path = write(tmp_path, 'patch.aps', gba_build(SOURCE, bytes(target), offsets))

    with APSGBAFormat(path) as patch:
        assert patch.source_size == len(SOURCE)
        assert patch.target_size == size
        assert patch.size is None
        assert [record.offset for record in patch.records] == list(offsets)
        assert patch.records[0].info == {'offset': 0x10000, 'size': 0x10000, 'type': 'XOR Block'}
        assert patch.info['records'] == 2
        assert patch.verify(BytesIO(SOURCE))
        assert not patch.verify()
        out = BytesIO(b'junk' * 0x20000)
        patch.apply(BytesIO(SOURCE), rw(out))
        assert out.getvalue() == target

        in_place = BytesIO(SOURCE)
        patch.apply(rw(in_place))
        assert in_place.getvalue() == target

        with patch.with_source(BytesIO(SOURCE)) as attached:
            assert attached.size == size
            assert attached.read() == target
            attached.seek(0x10003)
            assert attached.read(4) == target[0x10003:0x10007]
            assert attached == patch
            assert hash(attached) == hash(patch)


def test_gba_overlapping_records(tmp_path: Path) -> None:
    '''Overlapping APS (GBA) records MUST each XOR the source, with later records taking precedence.'''
    record = (0x8000).to_bytes(4, 'little') + crc(SOURCE[0x8000:0x18000]).to_bytes(2, 'little') + bytes(2) + b'\x01' * 0x10000
    later = (0x10000).to_bytes(4, 'little') + crc(SOURCE[0x10000:0x20000]).to_bytes(2, 'little') + bytes(2) + b'\x02' * 0x10000
    data = b'APS1' + len(SOURCE).to_bytes(4, 'little') * 2 + record + later
    path = write(tmp_path, 'patch.aps', data)

    with APSGBAFormat(path) as patch:
        out = BytesIO()
        patch.apply(BytesIO(SOURCE), rw(out))

    expected = bytearray(SOURCE)
    expected[0x8000:0x10000] = bytes(x ^ 1 for x in SOURCE[0x8000:0x10000])
    expected[0x10000:0x20000] = bytes(x ^ 2 for x in SOURCE[0x10000:0x20000])
    assert out.getvalue() == expected


def test_gba_verify(tmp_path: Path) -> None:
    '''APS (GBA) sources MUST have the source size and the source CRC of every block.'''
    target = SOURCE[:0x10000] + bytes(0x20000)
    path = write(tmp_path, 'patch.aps', gba_build(SOURCE, target, (0x10000, 0x20000)))
    changed = bytearray(SOURCE)
    changed[0x2ffff] ^= 1

    with APSGBAFormat(path) as patch:
        assert patch.verify(BytesIO(SOURCE))
        assert not patch.verify(BytesIO(bytes(changed)))
        assert not patch.verify(BytesIO(SOURCE + b'\0'))
        assert patch.verify(BytesIO(changed[:0x10000] + SOURCE[0x10000:]))

        with patch.with_source(BytesIO(bytes(changed))) as attached, pytest.raises(InvalidSource):
            attached.read()


def test_gba_record_past_source(tmp_path: Path) -> None:
    '''Source CRCs MUST cover only the part of a block inside the source, which is read as zero past its end.'''
    target = SOURCE + b'\xaa' * 0x10000
    path = write(tmp_path, 'patch.aps', gba_build(SOURCE, target, (len(SOURCE),)))

    with APSGBAFormat(path) as patch:
        assert patch.records[0].source_crc == 0xffff
        assert patch.verify(BytesIO(SOURCE))

        with patch.with_source(BytesIO(SOURCE)) as attached:
            assert attached.read() == target


@pytest.mark.parametrize('data', (b'APS1' + bytes(7), gba_patch()[:-1], b'APS2' + gba_patch()[4:]))
def test_gba_invalid_load(data: bytes, tmp_path: Path) -> None:
    '''Loading malformed APS (GBA) patches MUST raise InvalidPatch, even when detection is bypassed.'''
    with pytest.raises(InvalidPatch):
        APSGBAFormat(write(tmp_path, 'patch.aps', data))

    with pytest.raises(InvalidPatch):
        APSGBAFormat(_Snapshot(stream=BytesIO(data), size=len(data), name='bad', path=tmp_path / 'bad.aps'))


def test_gba_limits(tmp_path: Path) -> None:
    '''APS (GBA) patches MUST honor the record and output size limits.'''
    path = write(tmp_path, 'patch.aps', gba_patch(2))

    with pytest.raises(InvalidPatch, match='budget'):
        APSGBAFormat(path, limits=PatchLimits(max_records=1))

    with pytest.raises(InvalidPatch, match='budget'):
        APSGBAFormat(path, limits=PatchLimits(max_output_size=0x1ffff))


def test_gba_equality(tmp_path: Path) -> None:
    '''APS (GBA) patches MUST compare equal exactly when their sizes and records are.'''
    with APSGBAFormat(write(tmp_path, 'a.aps', gba_patch())) as a, APSGBAFormat(write(tmp_path, 'b.aps', gba_patch())) as b:
        assert a == b
        assert a != object()

        with APSGBAFormat(write(tmp_path, 'c.aps', gba_patch()[:-1] + b'\1')) as c:
            assert a != c


def n64_build(records: bytes, size: int, patch_type: int = 0, header: bytes = b'NXE' + bytes(range(8))) -> bytes:
    data = b'APS10' + bytes((patch_type, 0)) + b'Test patch'.ljust(50, b' ')

    if patch_type == 1:
        data += b'\x01' + header + bytes(5)

    return data + size.to_bytes(4, 'little') + records


#: An N64 ROM header fragment with the CRC at 0x10 and the cart ID at 0x3c.
ROM: Final = bytes(0x10) + bytes(range(8)) + bytes(0x24) + b'NXE' + bytes(range(0x41)) * 4


@pytest.mark.parametrize('size', (len(ROM), len(ROM) - 0x10, len(ROM) + 0x10))
@pytest.mark.parametrize('patch_type', (0, 1))
def test_n64_apply(size: int, patch_type: int, tmp_path: Path) -> None:
    '''APS (N64) data and RLE records MUST be written over the source resized to the destination size.'''
    records = (
        (0x50).to_bytes(4, 'little') + b'\x03' + b'abc' +
        (0x51).to_bytes(4, 'little') + b'\x00' + b'\xff\x04' +
        (0x60).to_bytes(4, 'little') + b'\x00' + b'\xee\x00' +
        (size - 2).to_bytes(4, 'little') + b'\x04' + b'wxyz'
    )
    path = write(tmp_path, 'patch.aps', n64_build(records, size, patch_type))
    expected = bytearray(ROM[:size].ljust(size, b'\0'))
    expected[0x50:0x55] = b'a\xff\xff\xff\xff'
    expected[size - 2:] = b'wx'

    with APSN64Format(path) as patch:
        assert patch.target_size == size
        assert patch.description == 'Test patch'
        assert patch.n64_specific == bool(patch_type)
        assert len(patch.records) == 4
        assert patch.records[1].data == b'\xff' * 4
        assert [record.info['type'] for record in patch.records] == ['Data', 'RLE Data', 'RLE Data', 'Data']
        assert patch.verify(BytesIO(ROM))
        assert not patch.verify()
        out = BytesIO(b'junk' * 0x100)
        patch.apply(BytesIO(ROM), rw(out))
        assert out.getvalue() == expected

        with patch.with_source(BytesIO(ROM)) as attached:
            assert attached.read() == expected
            attached.seek(0x4f)
            assert attached.read(3) == expected[0x4f:0x52]
            assert attached == patch
            assert hash(attached) == hash(patch)


def test_n64_specific_info_and_verify(tmp_path: Path) -> None:
    '''N64 specific patches MUST compare the stored cart ID and CRC with the source bytes as stored.'''
    path = write(tmp_path, 'patch.aps', n64_build(b'', len(ROM), 1))

    with APSN64Format(path) as patch:
        assert patch.image_format == 1
        assert patch.info['cart_id'] == 'NXE'
        assert patch.info['crc'] == '0001020304050607'
        assert patch.info['image_format'] == 'CD64/Z64/Wc/SP'
        assert patch.verify(BytesIO(ROM))
        assert not patch.verify(BytesIO(ROM[:0x3e]))
        assert not patch.verify(BytesIO(ROM[:0x3c] + b'NXJ' + ROM[0x3f:]))
        assert not patch.verify(BytesIO(ROM[:0x10] + bytes(8) + ROM[0x18:]))

    with APSN64Format(write(tmp_path, 'simple.aps', n64_build(b'', 4))) as patch:
        assert patch.image_format is None
        assert 'cart_id' not in patch.info
        assert patch.verify(BytesIO(b''))


def test_n64_v64_info(tmp_path: Path) -> None:
    with APSN64Format(write(tmp_path, 'patch.aps', n64_patch(1, image_format=0))) as patch:
        assert patch.info['image_format'] == 'Doctor V64'


@pytest.mark.parametrize('data', (
    n64_patch()[:0x3c],
    n64_patch(1, records=b'')[:-1],
    b'APS11' + n64_patch()[5:],
    n64_patch(2),
    n64_patch(encoding=1),
    n64_patch(1, image_format=2),
    n64_patch()[:-1],
    n64_patch() + bytes(4),
    n64_patch() + bytes(6),
))
def test_n64_invalid_load(data: bytes, tmp_path: Path) -> None:
    '''Loading malformed APS (N64) patches MUST raise InvalidPatch, even when detection is bypassed.'''
    with pytest.raises(InvalidPatch):
        APSN64Format(write(tmp_path, 'patch.aps', data))

    with pytest.raises(InvalidPatch):
        APSN64Format(_Snapshot(stream=BytesIO(data), size=len(data), name='bad', path=tmp_path / 'bad.aps'))


def test_n64_limits(tmp_path: Path) -> None:
    '''APS (N64) patches MUST honor the record and output size limits.'''
    path = write(tmp_path, 'patch.aps', n64_patch())

    with pytest.raises(InvalidPatch, match='budget'):
        APSN64Format(path, limits=PatchLimits(max_records=1))

    with pytest.raises(InvalidPatch, match='budget'):
        APSN64Format(path, limits=PatchLimits(max_output_size=0x3fffff))


def test_n64_equality(tmp_path: Path) -> None:
    with APSN64Format(write(tmp_path, 'a.aps', n64_patch(1))) as a, APSN64Format(write(tmp_path, 'b.aps', n64_patch(1))) as b:
        assert a == b
        assert a != object()

        with APSN64Format(write(tmp_path, 'c.aps', n64_patch(1, image_format=0))) as c:
            assert a != c


@pytest.mark.parametrize('in_place', (False, True))
@pytest.mark.parametrize('variant', ('gba-size', 'gba-crc', 'n64-cart-id', 'n64-crc'))
def test_apply_rejects_invalid_source(variant: str, in_place: bool, tmp_path: Path) -> None:
    patch_type: type[APSGBAFormat | APSN64Format]
    if variant.startswith('gba'):
        data = gba_build(SOURCE, bytes(len(SOURCE)), (0,))
        patch_type = APSGBAFormat
        invalid = SOURCE[:-1] if variant == 'gba-size' else b'X' + SOURCE[1:]
    else:
        data = n64_build(b'', len(ROM), 1)
        patch_type = APSN64Format
        offset = 0x3c if variant == 'n64-cart-id' else 0x10
        invalid = ROM[:offset] + b'X' + ROM[offset + 1:]

    source = BytesIO(invalid)
    target = source if in_place else BytesIO(b'original target')
    source.seek(2)
    target.seek(2)
    with patch_type(write(tmp_path, 'patch.aps', data)) as patch, pytest.raises(InvalidSource):
        patch.apply(rw(source), rw(target))

    assert source.getvalue() == invalid
    assert target.getvalue() == (invalid if in_place else b'original target')
    assert source.tell() == target.tell() == 2


@pytest.mark.parametrize('size', (0x30000, 0x28000, 0x38000, 0x40000))
def test_gba_generate(size: int, tmp_path: Path) -> None:
    '''APS (GBA) generation MUST produce valid patches for same-size, shrunk, and extended targets.'''
    assert issubclass(APSGBAFormat, CreatablePatch)
    assert APSGBAFormat.META.create

    # Identical files produce a 12-byte header with zero records.
    same = BytesIO(SOURCE)
    empty_patch = APSGBAFormat.generate(same, BytesIO(SOURCE))
    assert empty_patch == b'APS1' + len(SOURCE).to_bytes(4, 'little') * 2

    target_data = bytearray(SOURCE[:size].ljust(size, b'\0'))
    target_data[0x10005] ^= 0x5a

    if size > len(SOURCE):
        target_data[-1] = 0x77

    source = BytesIO(SOURCE)
    target = BytesIO(target_data)
    source.seek(0x5)
    target.seek(0x7)

    progress: list[int] = []
    with observe_generation(progress.append):
        generated = APSGBAFormat.generate(source, target)

    assert source.tell() == 0x5
    assert target.tell() == 0x7
    assert progress and progress[-1] == size

    path = write(tmp_path, 'gen_gba.aps', generated)
    with APSGBAFormat(path, BytesIO(SOURCE)) as patch:
        assert patch.source_size == len(SOURCE)
        assert patch.target_size == size
        assert patch.verify()
        assert patch.read() == bytes(target_data)


def test_gba_generate_errors_and_convert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''APS (GBA) generation MUST reject oversized files and unknown flags, and convert() MUST work.'''
    with pytest.raises(ValueError, match='Unknown flag'):
        APSGBAFormat.generate(BytesIO(b'a'), BytesIO(b'b'), {'unknown': True})

    monkeypatch.setattr('frit.core.file.patch.aps._GBA_MAX_SIZE', 4)
    src = BytesIO(b'12345')
    src.seek(2)
    with pytest.raises(InvalidSource):
        APSGBAFormat.generate(src, BytesIO(b'1234'))
    assert src.tell() == 2

    tgt = BytesIO(b'12345')
    tgt.seek(3)
    with pytest.raises(InvalidTarget):
        APSGBAFormat.generate(BytesIO(b'1234'), tgt)
    assert tgt.tell() == 3

    monkeypatch.undo()
    n64_path = write(tmp_path, 'src.aps', n64_build((0x10).to_bytes(4, 'little') + b'\x02XY', len(ROM)))
    with APSN64Format(n64_path, BytesIO(ROM)) as src_patch:
        converted = APSGBAFormat.convert(src_patch)

    gba_path = write(tmp_path, 'conv.aps', converted)
    with APSGBAFormat(gba_path, BytesIO(ROM)) as dst_patch:
        assert dst_patch.read() == ROM[:0x10] + b'XY' + ROM[0x12:]


@pytest.mark.parametrize('size', (len(ROM), len(ROM) - 0x10, len(ROM) + 0x20))
def test_n64_generate_basic_and_rle(size: int, tmp_path: Path) -> None:
    '''APS (N64) generation MUST handle modifications, resizing, long runs, and RLE records.'''
    assert issubclass(APSN64Format, CreatablePatch)
    assert APSN64Format.META.create

    # Identical files produce a simple header with zero records.
    same = APSN64Format.generate(BytesIO(ROM), BytesIO(ROM))
    assert len(same) == 0x3d
    assert same[:7] == b'APS10\x00\x00'

    target_data = bytearray(ROM[:size].ljust(size, b'\0'))
    # Standalone RLE run (>= 3), mixed literal + RLE (>= 8), and long > 255 byte runs.
    target_data[0x10:0x15] = b'\xaa' * 5
    target_data[0x30:0x42] = b'abcd' + b'\xbb' * 10 + b'efgh'
    if size > len(ROM):
        target_data[len(ROM):len(ROM) + 0x10] = b'\xcc' * 0x10

    source = BytesIO(ROM)
    target = BytesIO(target_data)
    source.seek(0x4)
    target.seek(0x6)

    progress: list[int] = []
    with observe_generation(progress.append):
        generated = APSN64Format.generate(source, target)

    assert source.tell() == 0x4
    assert target.tell() == 0x6
    assert progress and progress[-1] == size

    path = write(tmp_path, 'gen_n64.aps', generated)
    with APSN64Format(path, BytesIO(ROM)) as patch:
        assert not patch.n64_specific
        assert patch.image_format is None
        assert patch.target_size == size
        assert any(isinstance(rec, APSN64RLERecord) for rec in patch.records)
        assert any(isinstance(rec, APSN64Record) for rec in patch.records)
        assert patch.read() == bytes(target_data)


def test_n64_generate_long_runs(tmp_path: Path) -> None:
    '''APS (N64) generation MUST split literal and RLE runs exceeding 255 bytes.'''
    source_data = bytes(0x400)
    target_data = bytearray(source_data)
    target_data[0x10:0x130] = bytes((x % 251) + 1 for x in range(0x120))
    target_data[0x200:0x320] = b'\xee' * 0x120

    generated = APSN64Format.generate(BytesIO(source_data), BytesIO(target_data))
    path = write(tmp_path, 'long.aps', generated)
    with APSN64Format(path, BytesIO(source_data)) as patch:
        assert patch.read() == bytes(target_data)


def test_n64_generate_specific_and_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''APS (N64) generation MUST support n64-specific and v64 flags, reject invalid inputs, and convert().'''
    target_data = ROM[:0x50] + b'Z64!' + ROM[0x54:]

    z64_patch = APSN64Format.generate(BytesIO(ROM), BytesIO(target_data), {'n64-specific': True})
    with APSN64Format(write(tmp_path, 'z64.aps', z64_patch), BytesIO(ROM)) as patch:
        assert patch.n64_specific
        assert patch.image_format == 1
        assert patch.verify()
        assert patch.read() == target_data

    v64_patch = APSN64Format.generate(BytesIO(ROM), BytesIO(target_data), {'n64-specific': True, 'v64': True})
    with APSN64Format(write(tmp_path, 'v64.aps', v64_patch), BytesIO(ROM)) as patch:
        assert patch.n64_specific
        assert patch.image_format == 0
        assert patch.verify()
        assert patch.read() == target_data

    short = BytesIO(b'short')
    short.seek(2)
    with pytest.raises(InvalidSource):
        APSN64Format.generate(short, BytesIO(b'short'), {'n64-specific': True})
    assert short.tell() == 2

    with pytest.raises(ValueError, match='Unknown flag'):
        APSN64Format.generate(BytesIO(b'a'), BytesIO(b'b'), {'unknown': True})
    with pytest.raises(ValueError, match='must be of type bool'):
        APSN64Format.generate(BytesIO(b'a'), BytesIO(b'b'), {'v64': 1})

    monkeypatch.setattr('frit.core.file.patch.aps._N64_MAX_SIZE', 4)
    tgt = BytesIO(b'12345')
    tgt.seek(1)
    with pytest.raises(InvalidTarget):
        APSN64Format.generate(BytesIO(b'1234'), tgt)
    assert tgt.tell() == 1

    monkeypatch.undo()
    gba_path = write(tmp_path, 'src_gba.aps', gba_build(SOURCE, SOURCE[:0x10000] + b'X' + SOURCE[0x10001:], (0x10000,)))
    with APSGBAFormat(gba_path, BytesIO(SOURCE)) as src_patch:
        converted = APSN64Format.convert(src_patch)

    n64_path = write(tmp_path, 'conv_n64.aps', converted)
    with APSN64Format(n64_path, BytesIO(SOURCE)) as dst_patch:
        assert dst_patch.read() == SOURCE[:0x10000] + b'X' + SOURCE[0x10001:]
