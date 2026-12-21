# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for IBM PC TeleDisk images.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.ibm.pc import PCTeleDisk, RawFloppy
from frit.core.rom.header.exceptions import BadHeader
from frit.core.rom.magnetic.disk.td0 import td0_crc
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path


def _header(*, signature: bytes = b'TD', version: int = 21, drive: int = 1, stepping: int = 0) -> bytes:
    data = signature + bytes((0, 0, version, 0, drive, stepping, 0, 1))
    return data + td0_crc(data).to_bytes(2, 'little')


def _track(sectors: int) -> bytes:
    data = bytes((sectors, 0, 0))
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


def test_advanced_compression_and_comment(tmp_path: Path) -> None:
    # Synthetic comment and one repeated-pair sector, compressed independently using LHa -lh1-.
    compressed = bytes.fromhex('5065c96302b1b90c2bd7f9b70202835b816dc415ad9c7558723180bb379ce8b0')
    path = tmp_path / 'compressed.td0'
    path.write_bytes(_header(signature=b'td', stepping=0x80) + compressed)
    disk = PCTeleDisk(path)
    assert PCTeleDisk.file_match(path) is FormatMatch.HEURISTIC_MATCH
    assert disk.info['comment'] == 'A\nxyz'
    assert disk['disk'].read() == b'AB' * 256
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
