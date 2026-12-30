# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for IBM PC TeleDisk images.'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from frit.core.formats.ibm import pc
from frit.core.formats.ibm.pc import PCStandardDSK, PCTeleDisk, RawFloppy
from frit.core.rom.header.exceptions import BadHeader
from frit.core.rom.magnetic.disk.td0 import td0_crc
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _header(*, signature: bytes = b'TD', version: int = 21, drive: int = 1, stepping: int = 0) -> bytes:
    data = signature + bytes((0, 0, version, 0, drive, stepping, 0, 1))
    return data + td0_crc(data).to_bytes(2, 'little')


def _track(sectors: int, *, cylinder: int = 0) -> bytes:
    data = bytes((sectors, cylinder, 0))
    return data + bytes((td0_crc(data) & 255,))


def _record(data: bytes, *, flags: int = 0, size_code: int = 2) -> bytes:
    return bytes((0, 0, 1, size_code, flags, td0_crc(data) & 255))


@pytest.mark.parametrize(('payload', 'decoded'), (
    (b'\x00' + bytes(512), bytes(512)),
    (b'\x01\x00\x01AB', b'AB' * 256),
    (b'\x01\x80\x00AB\x80\x00CD', b'AB' * 128 + b'CD' * 128),
    (b'\x02\x00\x04ABCD\x03\x3f01234567\x00\x04WXYZ', b'ABCD' + b'01234567' * 63 + b'WXYZ'),
))
def test_normal_sector_encodings(tmp_path: Path, payload: bytes, decoded: bytes) -> None:
    path = tmp_path / 'sectors.td0'
    path.write_bytes(_header() + _track(1) + _record(decoded) + len(payload).to_bytes(2, 'little') + payload + b'\xff')
    assert PCTeleDisk.file_match(path) is FormatMatch.HEURISTIC_MATCH
    disk = PCTeleDisk(path)
    assert disk.geometry is not None and disk.geometry.sectors == 1
    assert disk['disk'].read() == decoded
    assert 'comment' not in disk.info


def test_advanced_compression_and_comment(tmp_path: Path) -> None:
    # Synthetic comment and one repeated-pair sector, compressed independently using LHa -lh1-.
    compressed = bytes.fromhex('5065c96302b1b90c2bd7f9b70202835b816dc415ad9c7558723180bb379ce8b0')
    path = tmp_path / 'compressed.td0'
    path.write_bytes(_header(signature=b'td', stepping=0x80) + compressed)
    disk = PCTeleDisk(path)
    assert PCTeleDisk.file_match(path) is FormatMatch.HEURISTIC_MATCH
    assert disk.info['comment'] == 'A\nxyz'
    assert disk['disk'].read() == b'AB' * 256
    # RetroArch reads the file as it is stored, without decompressing it.
    check_ids(disk, path.read_bytes())
    with pytest.raises(ValueError, match='TeleDisk capture information'):
        RawFloppy.convert(disk, tmp_path / 'comment.ima')


@pytest.mark.parametrize(('body', 'error'), (
    (b'', 'Truncated TeleDisk'),
    (b'\x01\x00\x00\x00', 'track address or CRC'),
    (_track(0) * 2 + b'\xff', 'track address or CRC'),
    (_track(1) + _record(bytes(512)) + b'\x00\x00', 'Empty TeleDisk'),
    (_track(1) + _record(bytes(512)) + b'\x01\x00\x03', 'sector encoding'),
    (_track(1) + _record(b'AB' * 256) + b'\x05\x00\x01\x00\x01CD', 'sector data CRC'),
))
def test_incomplete_or_corrupt_records(tmp_path: Path, body: bytes, error: str) -> None:
    path = tmp_path / 'invalid.td0'
    path.write_bytes(_header() + (body or b'\x01'))
    assert PCTeleDisk.file_match(path) is FormatMatch.NO_MATCH
    with pytest.raises(BadHeader, match=error):
        PCTeleDisk(path)


def test_missing_data_and_ambiguous_platform(tmp_path: Path) -> None:
    path = tmp_path / 'missing.td0'
    records = _track(1) + _record(b'', flags=0x20) + b'\xff'
    path.write_bytes(_header(drive=0) + records)
    assert PCTeleDisk.file_match(path) is FormatMatch.NO_MATCH
    assert 'disk' not in PCTeleDisk(path)
    path = tmp_path / 'pc-missing.td0'
    path.write_bytes(_header() + records)
    assert PCTeleDisk.file_match(path) is FormatMatch.HEURISTIC_MATCH
    assert 'disk' not in PCTeleDisk(path)


def test_old_advanced_compression(tmp_path: Path) -> None:
    path = tmp_path / 'old.td0'
    path.write_bytes(_header(signature=b'td', version=12) + b'\xff')
    assert PCTeleDisk.file_match(path) is FormatMatch.NO_MATCH
    with pytest.raises(BadHeader, match=r'1\.x advanced compression'):
        PCTeleDisk(path)


@pytest.mark.parametrize(('payload', 'reason'), (
    (b'\x02\x0e\x01', 'pattern exceeds'),
    (b'\x02\x01', 'sector encoding'),
    (b'\x02\x00\x05abc', 'sector run'),
    (b'\x02\x00\x01a', 'sector length'),
))
def test_invalid_sector_runs(tmp_path: Path, payload: bytes, reason: str) -> None:
    path = tmp_path / 'runs.td0'
    path.write_bytes(_header() + _track(1) + _record(b'') + len(payload).to_bytes(2, 'little') + payload + b'\xff')
    with pytest.raises(BadHeader, match=reason):
        PCTeleDisk(path)


def test_invalid_comment_and_version(tmp_path: Path) -> None:
    comment = tmp_path / 'comment.td0'
    comment.write_bytes(_header(stepping=0x80) + b'\x01' + bytes(9) + b'\xff')
    with pytest.raises(BadHeader, match='comment CRC'):
        PCTeleDisk(comment)
    future = tmp_path / 'version.td0'
    future.write_bytes(_header(version=22) + b'\xff')
    with pytest.raises(BadHeader, match='version'):
        PCTeleDisk(future)


@pytest.mark.parametrize(('limit', 'reason'), ((1, 'expanded size'), (16, 'sector data size')))
def test_track_expansion_limits(monkeypatch: pytest.MonkeyPatch, limit: int, reason: str) -> None:
    monkeypatch.setattr(pc, 'MAX_DSK_SIZE', limit)
    source = BytesIO(_track(1) + _record(b''))
    with pytest.raises(BadHeader, match=reason):
        pc._read_records(source.read, comment=False, sides=1)


def test_container_size_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / 'bounded.td0'
    path.write_bytes(_header() + b'\xff')
    monkeypatch.setattr(pc, 'MAX_DSK_SIZE', 12)
    with pytest.raises(BadHeader, match='container size'):
        PCTeleDisk(path)


@pytest.mark.parametrize(('track_header', 'tail'), ((b'', b'\xff'), (_track(0), b'\xff'), (_track(1), _track(0, cylinder=1) + b'\xff')))
def test_incomplete_disk_layout(tmp_path: Path, track_header: bytes, tail: bytes) -> None:
    path = tmp_path / 'incomplete.td0'
    payload = _record(bytes(512)) + b'\x05\x00\x01\x00\x01\0\0' if any(track_header) else b''
    path.write_bytes(_header() + track_header + payload + tail)
    disk = PCTeleDisk(path)
    assert disk.geometry is None
    with pytest.raises(ValueError, match='complete rectangular'):
        RawFloppy.convert(disk, tmp_path / 'not-written.ima')


@pytest.mark.parametrize(('drive', 'flags', 'reason'), ((2, 0, 'drive or timing'), (1, 1, 'sector status')))
def test_unrepresentable_teledisk_metadata(tmp_path: Path, drive: int, flags: int, reason: str) -> None:
    path = tmp_path / 'metadata.td0'
    path.write_bytes(_header(drive=drive) + _track(1) + _record(bytes(512), flags=flags) + b'\x05\0\x01\0\x01\0\0\xff')
    with pytest.raises(ValueError, match=reason):
        PCStandardDSK.convert(PCTeleDisk(path), tmp_path / 'not-written.dsk')


def test_missing_teledisk_writer_payload() -> None:
    sector = pc.TD0Sector(cylinder=0, head=0, number=1, size_code=2, flags=0x20, data=None)
    track = pc.TD0Track(cylinder=0, head=0, fm=False, sectors=(sector,))
    disk = pc.TD0Disk(tracks=(track,), sides=1, comment=None, rate=0, drive=1, stepping=0, dos_only=False)
    with pytest.raises(ValueError, match='without data'):
        pc.encode_td0_disk(disk)


def test_empty_huffman_stream() -> None:
    assert bytes(pc._decompress_td0(b'')) == b''


def test_huffman_frequency_rescaling() -> None:
    tree = pc._HuffmanTree()
    for symbol in range(32768):
        expected = symbol % 256
        node = tree.parents[expected + pc._NODES]
        bits = []
        while node != pc._ROOT:
            parent = tree.parents[node]
            bits.append(node - tree.children[parent])
            node = parent
        assert tree.read_symbol(reversed(bits)) == expected
    assert tree.frequencies[pc._ROOT] < 32768


def test_libretro_id(tmp_path: Path) -> None:
    '''The libretro ID MUST be the CRC32 of the file, as RetroArch does not list `.td0` in extension_to_file_type().'''
    data = _header() + _track(1) + _record(b'AB' * 256) + b'\x05\x00\x01\x00\x01AB\xff'
    path = tmp_path / 'floppy.td0'
    path.write_bytes(data)
    rom = PCTeleDisk(path)
    assert rom['disk'].read() == b'AB' * 256
    check_ids(rom, data)
