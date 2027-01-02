# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for IBM PC floppy disk images.'''

import struct

from binascii import crc_hqx
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.ibm import pc
from frit.core.formats.ibm.pc import PCExtendedDSK, PCMFMDisk, PCStandardDSK, PCTeleDisk, RawFloppy
from frit.core.rom.base import ROMFSFile, ROMFSImage
from frit.core.rom.header.exceptions import BadHeader
from frit.core.rom.magnetic.base import MagneticMedia
from frit.core.rom.magnetic.disk.td0 import encode_td0_disk
from frit.core.types.format import FormatMatch
lazy from frit.core.file import open_file
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.core.rom.base import ROM


def _floppy(*, cylinders: int = 40, heads: int = 1, sectors: int = 8) -> bytes:
    count = cylinders * heads * sectors
    data = bytearray(count * 512)
    data[:0xb] = b'\xeb\x3c\x90MSDOS5.0'
    struct.pack_into('<HBHBHHBHHH', data, 0xb, 512, 1, 1, 2, 64, count, 0xfe, 1, sectors, heads)
    data[0x1fe:0x200] = b'\x55\xaa'
    data[0x200:0x205] = b'\xfe\xff\xff\xff\x0f'
    data[0x600:0x60c] = b'TEST    TXT\x20'
    data[0x61a:0x620] = b'\x02\x00\x04\x00\x00\x00'
    data[0xe00:0xe04] = b'TEST'
    return bytes(data)


def test_raw_floppy_standard_size_without_bpb(tmp_path: Path) -> None:
    for ext in ('.ima', '.flp', '.vfd'):
        path = tmp_path / f'blank{ext}'
        path.write_bytes(bytes(1440 * 1024))
        assert RawFloppy.file_match(path) is FormatMatch.EXTENSION_MATCH
    image = RawFloppy(tmp_path / 'blank.ima')
    assert image.geometry.cylinders == 80
    assert image.geometry.heads == 2
    assert image.geometry.sectors == 18
    assert image.media is MagneticMedia.FLOPPY_35


def test_raw_floppy_bpb_and_sector_data(tmp_path: Path) -> None:
    path = tmp_path / 'formatted.img'
    data = _floppy(cylinders=42)
    path.write_bytes(data)
    assert RawFloppy.file_match(path) is FormatMatch.HEURISTIC_MATCH
    assert RawFloppy.file_match(path, ignore_extensions=True) is FormatMatch.NO_MATCH
    for ext in ('.flp', '.vfd'):
        alias = tmp_path / f'formatted{ext}'
        alias.write_bytes(data)
        assert RawFloppy.file_match(alias) is FormatMatch.HEURISTIC_MATCH
    image = RawFloppy(path)
    assert image.media is MagneticMedia.FLOPPY_525
    assert image.info['cylinders'] == 42
    assert image['disk'].read() == data


def test_raw_floppy_rejects_unknown_geometry(tmp_path: Path) -> None:
    path = tmp_path / 'unknown.img'
    path.write_bytes(bytes(331 * 512))
    assert RawFloppy.file_match(path) is FormatMatch.NO_MATCH
    with pytest.raises(BadHeader, match='floppy geometry'):
        RawFloppy(path)


@pytest.mark.parametrize('bpb', (True, False))
def test_raw_floppy_fat_view(tmp_path: Path, bpb: bool) -> None:
    path = tmp_path / 'fat.ima'
    data = _floppy()
    path.write_bytes(data if bpb else bytes(512) + data[512:])
    rom = RawFloppy(path)
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert rom['data'] is fs
    member = fs.children['TEST.TXT']
    assert isinstance(member, ROMFSFile)
    logical_disk = rom['disk']
    expected = data if bpb else bytes(512) + data[512:]
    assert logical_disk.read(9) == expected[:9]
    assert fs.read(32) == expected[:32]
    assert member.read() == b'TEST'
    assert logical_disk.tell() == 9
    assert logical_disk.read(5) == expected[9:14]
    assert rom['disk'].size == len(data)


def _dsk(data: bytes, *, altered_track: int | None = None, status: int = 0) -> bytes:
    image = bytearray(256)
    image[:34] = b'MV - CPCEMU Disk-File\r\nDisk-Info\r\n'
    image[0x30:0x34] = struct.pack('<BBH', 40, 1, 256 + 8 * 512)
    for track in range(40):
        info = bytearray(256)
        info[:12] = b'Track-Info\r\n'
        info[0x10:0x18] = bytes((track, 0, 0, 0, 2, 8, 0x4e, 0xe5))
        for index in range(8):
            record = index + 1
            if track == altered_track and index == 1:
                record = 1
            info[0x18 + index * 8:0x20 + index * 8] = bytes((track, 0, record, 2, status, 0, 0, 0))
        image += info + data[track * 4096:(track + 1) * 4096]
    return bytes(image)


def test_pc_dsk_logical_sectors_and_platform_detection(tmp_path: Path) -> None:
    source = tmp_path / 'floppy.dsk'
    data = _floppy()
    source.write_bytes(_dsk(data))
    assert PCStandardDSK.file_match(source) is FormatMatch.HEURISTIC_MATCH
    assert PCStandardDSK(source)['disk'].read() == data

    ambiguous = tmp_path / 'ambiguous.dsk'
    ambiguous.write_bytes(_dsk(bytes(len(data))))
    assert PCStandardDSK.file_match(ambiguous) is FormatMatch.NO_MATCH
    assert PCStandardDSK(ambiguous)['disk'].read() == bytes(len(data))

    unusual = tmp_path / 'duplicate.dsk'
    unusual.write_bytes(_dsk(data, altered_track=1))
    assert PCStandardDSK.file_match(unusual) is FormatMatch.NO_MATCH
    assert 'disk' not in PCStandardDSK(unusual)


def test_pc_standard_dsk_raw_round_trip(tmp_path: Path) -> None:
    data = _floppy()
    raw = tmp_path / 'floppy.img'
    source = tmp_path / 'floppy.dsk'
    exported = tmp_path / 'export.ima'
    raw.write_bytes(data)
    assert PCStandardDSK.convert(RawFloppy(raw), source) is None
    assert source.read_bytes() == _dsk(data)
    assert RawFloppy.convert(PCStandardDSK(source), exported) is None
    assert exported.read_bytes() == data


def test_pc_dsk_lossy_conversion_is_rejected(tmp_path: Path) -> None:
    data = _floppy()
    source = tmp_path / 'status.dsk'
    target = tmp_path / 'export.img'
    source.write_bytes(_dsk(data, status=0x20))
    with pytest.raises(ValueError, match='discard floppy track or sector'):
        RawFloppy.convert(PCStandardDSK(source), target)
    assert not target.exists()

    ed = tmp_path / 'extended-density.ima'
    ed.write_bytes(_floppy(cylinders=80, heads=2, sectors=36))
    with pytest.raises(ValueError, match='cannot be represented'):
        PCStandardDSK.convert(RawFloppy(ed), tmp_path / 'large.dsk')


@pytest.mark.parametrize('extended', (False, True))
def test_pc_dsk_fat_filesystem(tmp_path: Path, extended: bool) -> None:
    path = tmp_path / 'fat.dsk'
    path.write_bytes((_edsk if extended else _dsk)(_floppy()))
    rom = (PCExtendedDSK if extended else PCStandardDSK)(path)
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert rom['data'] is fs
    member = fs.children['TEST.TXT']
    assert isinstance(member, ROMFSFile)
    assert member.read() == b'TEST'
    assert rom['disk'].read() == _floppy()


def _edsk(data: bytes, *, status: int = 0) -> bytes:
    image = bytearray(_dsk(data, status=status))
    image[:34] = b'EXTENDED CPC DSK File\r\nDisk-Info\r\n'
    image[0x32:0x34] = bytes(2)
    image[0x34:0x34 + 40] = b'\x11' * 40
    for track in range(40):
        start = 256 + track * 4352
        for sector in range(8):
            struct.pack_into('<H', image, start + 0x1e + sector * 8, 512)
    return bytes(image)


def test_pc_extended_dsk_sector_lengths_and_detection(tmp_path: Path) -> None:
    path = tmp_path / 'extended.dsk'
    data = _floppy()
    path.write_bytes(_edsk(data))
    assert PCExtendedDSK.file_match(path) is FormatMatch.HEURISTIC_MATCH
    assert PCStandardDSK.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert PCExtendedDSK(path)['disk'].read() == data

    irregular = tmp_path / 'irregular.dsk'
    image = bytearray(_edsk(data))
    struct.pack_into('<H', image, 256 + 0x1e, 256)
    irregular.write_bytes(image)
    assert PCExtendedDSK.file_match(irregular) is FormatMatch.NO_MATCH
    reopened = PCExtendedDSK(irregular)
    assert reopened.dsk is not None
    assert reopened.dsk.track_map[(0, 0)][0].size == 256
    assert 'disk' not in reopened


def test_pc_extended_dsk_to_and_from_raw(tmp_path: Path) -> None:
    data = _floppy()
    source = tmp_path / 'raw.ima'
    extended = tmp_path / 'extended.dsk'
    raw = tmp_path / 'roundtrip.img'
    source.write_bytes(data)
    assert PCExtendedDSK.convert(RawFloppy(source), extended) is None
    assert extended.read_bytes() == _edsk(data)
    assert RawFloppy.convert(PCExtendedDSK(extended), raw) is None
    assert raw.read_bytes() == data


def test_pc_dsk_container_conversion_preserves_sector_status_and_creator(tmp_path: Path) -> None:
    source = tmp_path / 'source.dsk'
    extended = tmp_path / 'extended.dsk'
    destination = tmp_path / 'destination.dsk'
    image = bytearray(_dsk(_floppy(), status=0x20))
    image[0x22:0x2a] = b'FRITTEST'
    source.write_bytes(image)
    assert PCExtendedDSK.convert(PCStandardDSK(source), extended) is None
    result = PCExtendedDSK(extended).dsk
    assert result is not None
    assert result.creator.rstrip('\0 ') == 'FRITTEST'
    assert result.track_map[(0, 0)][0].status1 == 0x20
    assert PCStandardDSK.convert(PCExtendedDSK(extended), destination) is None
    assert destination.read_bytes() == image
    with pytest.raises(ValueError, match='discard floppy track or sector'):
        RawFloppy.convert(PCExtendedDSK(extended), tmp_path / 'unsupported.img')


def test_pc_extended_dsk_incompatible_sector_length_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / 'short-sector.dsk'
    destination = tmp_path / 'standard.dsk'
    image = bytearray(_edsk(_floppy()))
    struct.pack_into('<H', image, 256 + 0x1e, 256)
    source.write_bytes(image)
    with pytest.raises(ValueError, match='cannot represent the extended sector lengths'):
        PCStandardDSK.convert(PCExtendedDSK(source), destination)
    assert not destination.exists()


def test_pc_extended_dsk_variable_allocations_keep_track_padding(tmp_path: Path) -> None:
    source = tmp_path / 'extended-padding.dsk'
    destination = tmp_path / 'standard-padding.dsk'
    data = _floppy()
    image = bytearray(_edsk(data))
    image[0x34] = 18
    image[256 + 4352:256 + 4352] = b'P' * 256
    source.write_bytes(image)
    assert PCStandardDSK.convert(PCExtendedDSK(source), destination) is None
    assert destination.read_bytes()[256 + 4352:256 + 4608] == b'P' * 256
    assert PCStandardDSK(destination)['disk'].read() == data


def _fixture_mfm_byte(value: int) -> bytes:
    '''Interleave data bits with zero clock bits; the sector reader extracts the data bits.'''
    word = sum((value & (1 << bit)) << bit for bit in range(8))
    return word.to_bytes(2, 'big')


def _mfm_fixture(data: bytes, *, interface: int = 0, first_record: int = 1) -> bytes:
    volume = bytearray(struct.pack('<7sHBHHBI', b'HXCMFM\0', 40, 1, 300, 250, interface, 19))
    lookup = tuple(map(_fixture_mfm_byte, range(256)))
    records = bytearray()
    sync = b'\x44\x89' * 3
    for cylinder in range(40):
        track = bytearray()
        for index in range(8):
            ident = bytes((0xfe, cylinder, 0, index + (first_record if cylinder == 0 else 1), 2))
            start = (8 * cylinder + index) * 512
            sector = b'\xfb' + data[start:start + 512]
            for field in (ident, sector):
                checksum = crc_hqx(b'\xa1' * 3 + field, 0xffff).to_bytes(2, 'big')
                track.extend(sync)
                track.extend(b''.join(lookup[value] for value in field + checksum))
        volume.extend(struct.pack('<HBII', cylinder, 0, len(track), 19 + 40 * 11 + len(records)))
        records.extend(track)
    return bytes(volume + records)


def test_pc_mfm_detection_and_decoded_sectors(tmp_path: Path) -> None:
    path = tmp_path / 'disk.mfm'
    data = _floppy()
    path.write_bytes(_mfm_fixture(data, interface=7))
    assert PCMFMDisk.file_match(path) is FormatMatch.HEURISTIC_MATCH
    image = PCMFMDisk(path)
    assert image.geometry is not None
    assert image.info['bitrate'] == 250
    assert image['disk'].read() == data

    other = tmp_path / 'other-interface.mfm'
    other.write_bytes(_mfm_fixture(data, interface=9))
    assert PCMFMDisk.file_match(other) is FormatMatch.NO_MATCH


@pytest.mark.parametrize(('target', 'suffix'), ((RawFloppy, '.ima'), (PCStandardDSK, '.dsk'), (PCExtendedDSK, '.dsk')))
def test_pc_mfm_sector_container_round_trips(tmp_path: Path, target: type[ROM], suffix: str) -> None:
    data = _floppy()
    source = tmp_path / ('source' + suffix)
    output = tmp_path / 'track-image.mfm'
    exported = tmp_path / ('exported' + suffix)
    content = data if target is RawFloppy else (_dsk if target is PCStandardDSK else _edsk)(data)
    source.write_bytes(content)
    assert PCMFMDisk.convert(target(source), output) is None
    assert PCMFMDisk.file_match(output) is FormatMatch.HEURISTIC_MATCH
    image = PCMFMDisk(output)
    assert image['disk'].read() == data
    assert target.convert(image, exported) is None
    assert exported.read_bytes() == content


def test_pc_mfm_export_rejects_unrepresentable_track_signal(tmp_path: Path) -> None:
    path = tmp_path / 'capture.mfm'
    image = _mfm_fixture(_floppy())
    path.write_bytes(image)
    destination = tmp_path / 'export.ima'
    with pytest.raises(ValueError, match='discard floppy track or sector'):
        RawFloppy.convert(PCMFMDisk(path), destination)
    assert not destination.exists()


def test_pc_mfm_fat_filesystem(tmp_path: Path) -> None:
    path = tmp_path / 'fat.mfm'
    path.write_bytes(_mfm_fixture(_floppy()))
    rom = PCMFMDisk(path)
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert rom['data'] is fs
    member = fs.children['TEST.TXT']
    assert isinstance(member, ROMFSFile)
    logical_disk = rom['disk']
    expected = _floppy()
    assert logical_disk.read(9) == expected[:9]
    assert fs.read(32) == expected[:32]
    assert member.read() == b'TEST'
    assert logical_disk.tell() == 9
    assert logical_disk.read(5) == expected[9:14]


@pytest.mark.parametrize(('format_class', 'ext'), (
    (RawFloppy, 'ima'), (PCStandardDSK, 'dsk'), (PCExtendedDSK, 'dsk'), (PCMFMDisk, 'mfm'),
))
def test_teledisk_conversion_round_trip(tmp_path: Path, format_class: type[ROM], ext: str) -> None:
    raw = tmp_path / 'original.ima'
    data = _floppy()
    raw.write_bytes(data)
    td0 = tmp_path / 'floppy.td0'
    target = tmp_path / f'extracted.{ext}'
    regenerated = tmp_path / 'regenerated.td0'
    assert PCTeleDisk.convert(RawFloppy(raw), td0) is None
    assert PCTeleDisk.file_match(td0) is FormatMatch.HEURISTIC_MATCH
    assert format_class.convert(PCTeleDisk(td0), target) is None
    assert format_class(target)['disk'].read() == data
    assert PCTeleDisk.convert(format_class(target), regenerated) is None
    assert regenerated.read_bytes() == td0.read_bytes()


@pytest.mark.parametrize('format_class', (PCStandardDSK, PCExtendedDSK))
def test_teledisk_dsk_preserves_status_and_interleave(tmp_path: Path, format_class: type[ROM]) -> None:
    source = tmp_path / 'source.dsk'
    capture = tmp_path / 'capture.td0'
    restored = tmp_path / 'restored.dsk'
    raw = tmp_path / 'floppy.ima'
    data = bytearray(_dsk(_floppy()))
    offset = 256 + 0x18
    first, second = data[offset:offset + 8], data[offset + 8:offset + 16]
    second[4:6] = b'\x20\x60'
    data[offset:offset + 16] = second + first
    data[512:1536] = data[1024:1536] + data[512:1024]
    source.write_bytes(data)
    if format_class is PCExtendedDSK:
        extended = tmp_path / 'source-extended.dsk'
        assert PCExtendedDSK.convert(PCStandardDSK(source), extended) is None
        source = extended
    assert PCTeleDisk.convert(format_class(source), capture) is None
    assert PCTeleDisk(capture)['disk'].read() == _floppy()
    assert format_class.convert(PCTeleDisk(capture), restored) is None
    assert restored.read_bytes() == source.read_bytes()
    with pytest.raises(ValueError, match='sector status or physical order'):
        RawFloppy.convert(PCTeleDisk(capture), raw)
    assert not raw.exists()


def test_teledisk_conversion_rejects_unrepresentable_metadata(tmp_path: Path) -> None:
    source = tmp_path / 'source.dsk'
    td0 = tmp_path / 'output.td0'
    source.write_bytes(_dsk(_floppy(), status=1))
    with pytest.raises(ValueError, match='DSK sector status'):
        PCTeleDisk.convert(PCStandardDSK(source), td0)
    changed = bytearray(_dsk(_floppy()))
    changed[34:40] = b'SAMPLE'
    source.write_bytes(changed)
    with pytest.raises(ValueError, match='DSK header or track information'):
        PCTeleDisk.convert(PCStandardDSK(source), td0)
    assert not td0.exists()


def test_teledisk_and_mfm_high_capacity_tracks(tmp_path: Path) -> None:
    raw = tmp_path / 'source.ima'
    raw.write_bytes(_floppy(cylinders=80, heads=2, sectors=21))
    mfm = tmp_path / 'floppy.mfm'
    td0 = tmp_path / 'floppy.td0'
    assert PCMFMDisk.convert(RawFloppy(raw), mfm) is None
    assert PCMFMDisk(mfm).info['bitrate'] == 500
    assert PCTeleDisk.convert(PCMFMDisk(mfm), td0) is None
    assert PCTeleDisk(td0)['disk'].read() == raw.read_bytes()


def test_teledisk_rejects_extended_density(tmp_path: Path) -> None:
    raw = tmp_path / 'source.ima'
    raw.write_bytes(bytes(2880 * 1024))
    target = tmp_path / 'unsupported.td0'
    with pytest.raises(ValueError, match='1000 kbit/s'):
        PCTeleDisk.convert(RawFloppy(raw), target)
    assert not target.exists()


@pytest.mark.parametrize('bpb', (True, False))
def test_teledisk_fat_view(tmp_path: Path, bpb: bool) -> None:
    raw = tmp_path / 'floppy.ima'
    data = _floppy()
    raw.write_bytes(data if bpb else bytes(512) + data[512:])
    target = tmp_path / 'filesystem.td0'
    assert PCTeleDisk.convert(RawFloppy(raw), target) is None
    disk = PCTeleDisk(target)
    fs = disk['fs0']
    assert isinstance(fs, ROMFSImage)
    assert disk['data'] is fs
    member = fs.children['TEST.TXT']
    assert isinstance(member, ROMFSFile)
    logical_disk = disk['disk']
    expected = raw.read_bytes()
    assert logical_disk.read(9) == expected[:9]
    assert fs.read(32) == expected[:32]
    assert member.read() == b'TEST'
    assert logical_disk.tell() == 9
    assert logical_disk.read(5) == expected[9:14]


@pytest.mark.parametrize(('extended', 'offset', 'replacement', 'reason'), (
    (True, 0x30, b'\xcd', 'Track count'),
    (True, 0x32, b'\xff\xff', 'Track allocation'),
    (True, 0x34, b'\x01', 'reserved DSK header'),
    (False, 0x34, b'\0', 'unformatted extended track'),
    (False, 0x32, b'\x01', 'reserved extended DSK header'),
    (True, 0x114, b'\x07', 'track sector size'),
    (True, 0x11e, b'\x01', 'reserved DSK sector'),
    (True, 256 + 40 * 4352, b'\x01', 'trailing metadata'),
))
def test_dsk_writer_rejects_unrepresentable_fields(extended: bool, offset: int, replacement: bytes, reason: str) -> None:
    data = bytearray(_dsk(_floppy()) if extended else _edsk(_floppy()))
    data[offset:offset + len(replacement)] = replacement
    with pytest.raises(ValueError, match=reason):
        pc.transcode_dsk(bytes(data), extended=extended)


def test_dsk_media_and_invalid_track_header(tmp_path: Path) -> None:
    good = tmp_path / 'valid.dsk'
    good.write_bytes(_dsk(_floppy()))
    assert PCStandardDSK(good).media is MagneticMedia.FLOPPY_525
    duplicate = tmp_path / 'duplicate.dsk'
    duplicate.write_bytes(_dsk(_floppy(), altered_track=0))
    assert PCStandardDSK(duplicate).media == 'Unknown'
    broken = tmp_path / 'bad-track.dsk'
    data = bytearray(good.read_bytes())
    data[256] = 0
    broken.write_bytes(data)
    assert PCStandardDSK.file_match(broken) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(BadHeader, match='Invalid DSK track layout'):
        PCStandardDSK(broken)


@pytest.mark.parametrize('defect', ('first-sector-id', 'duplicate-track', 'blank-track', 'none'))
def test_mfm_missing_sectors(tmp_path: Path, defect: str) -> None:
    path = tmp_path / 'capture.mfm'
    capture = bytearray(_mfm_fixture(bytes(len(_floppy())), first_record=2 if defect == 'first-sector-id' else 1))
    if defect == 'duplicate-track':
        capture[30:32] = b'\0\0'
    if defect == 'blank-track':
        _cyl, _head, length, offset = struct.unpack_from('<HBII', capture, 30)
        capture[offset:offset + length] = bytes(length)
    path.write_bytes(capture)
    disk = PCMFMDisk(path)
    assert ('disk' in disk) is (defect == 'none')
    assert 'fs0' not in disk


def test_mfm_track_capacity_and_input_length() -> None:
    geometry = pc.FloppyGeometry(cylinders=1, heads=1, sectors=63)
    with pytest.raises(ValueError, match='size does not match'):
        pc.encode_mfm_disk(geometry, b'')
    with pytest.raises(ValueError, match='do not fit'):
        pc.encode_mfm_disk(geometry, bytes(geometry.bytes))


def test_raw_diskette_rejects_ambiguous_geometry(tmp_path: Path) -> None:
    capture = tmp_path / 'small.td0'
    capture.write_bytes(encode_td0_disk(pc.td0_from_sectors(pc.FloppyGeometry(cylinders=1, heads=1, sectors=1), bytes(512))))
    with pytest.raises(ValueError, match='Raw output cannot retain'):
        RawFloppy.convert(PCTeleDisk(capture), tmp_path / 'small.ima')


def test_bpb_cannot_define_fractional_cylinders() -> None:
    data = _floppy(cylinders=42, heads=1, sectors=8)
    assert pc.bpb_geometry(data[:512], len(data)) == pc.FloppyGeometry(cylinders=42, heads=1, sectors=8)
    assert pc.bpb_geometry(data[:0x18] + b'\x09' + data[0x19:512], len(data)) is None


@pytest.mark.parametrize('malformed', (False, True))
def test_dsk_probe_restores_position(tmp_path: Path, malformed: bool) -> None:
    path = tmp_path / 'probe.dsk'
    data = bytearray(_dsk(_floppy()))
    if malformed:
        data[256] = 0
    path.write_bytes(data)
    source = open_file(path)
    source.file.seek(19)
    expected = FormatMatch.BAD_STRUCTURE if malformed else FormatMatch.HEURISTIC_MATCH
    assert PCStandardDSK._extra_match_checks({}, source, FormatMatch.FULL_MATCH) is expected
    assert source.file.tell() == 19


@pytest.mark.parametrize('extended', (False, True))
def test_dsk_transcode_rejects_zero_tracks(extended: bool) -> None:
    image = bytearray((_dsk if extended else _edsk)(_floppy()))
    image[0x30] = 0
    with pytest.raises(ValueError, match='no tracks'):
        pc.transcode_dsk(bytes(image), extended=extended)


@pytest.mark.parametrize(('name', 'format_class', 'build'), (
    ('floppy.img', RawFloppy, bytes),
    ('floppy.ima', RawFloppy, bytes),
    ('floppy.dsk', PCStandardDSK, _dsk),
    ('extended.dsk', PCExtendedDSK, _edsk),
    ('floppy.mfm', PCMFMDisk, _mfm_fixture),
))
def test_libretro_id(name: str, format_class: type[ROM], build: Callable[[bytes], bytes], tmp_path: Path) -> None:
    '''The libretro ID MUST be the CRC32 of the file, as RetroArch does not list the extensions of floppy images in extension_to_file_type().'''
    data = build(_floppy())
    path = tmp_path / name
    path.write_bytes(data)
    check_ids(format_class(path), data)
