# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for QCOW v1 disk images.'''

import struct
import zlib

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.ibm.pc import QCOW, QCOW2, RawHardDisk
from frit.core.rom.header.exceptions import BadHeader
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path


def _qcow(
    *, encryption: int = 0, compressed: bool = False, backing: bytes = b'', payload: bytes | None = None,
) -> tuple[bytearray, bytes]:
    image = bytearray(1536)
    struct.pack_into('>4sIQIIQBBHIQ', image, 0, b'QFI\xfb', 1, 48 if backing else 0, len(backing), 0, 1024, 9, 6, 0, encryption, 128)
    image[48:48 + len(backing)] = backing
    struct.pack_into('>Q', image, 128, 512)
    data = payload if payload is not None else bytes(range(256)) * 2
    if compressed:
        compressor = zlib.compressobj(wbits=-12)
        compressed_data = compressor.compress(data) + compressor.flush()
        struct.pack_into('>Q', image, 512, (1 << 63) | (len(compressed_data) << 54) | 1024)
        image[1024:1024 + len(compressed_data)] = compressed_data
    else:
        struct.pack_into('>Q', image, 512, 1024)
        image[1024:1536] = data
    return image, data


@pytest.mark.parametrize('compressed', (False, True))
def test_qcow_guest_data_and_sparse_cluster(tmp_path: Path, compressed: bool) -> None:
    path = tmp_path / 'disk.qcow'
    image, data = _qcow(compressed=compressed)
    path.write_bytes(image)
    assert QCOW.file_match(path) is FormatMatch.FULL_MATCH
    assert QCOW.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    assert QCOW2.file_match(path) is FormatMatch.NO_MATCH
    rom = QCOW(path)
    assert rom.info['virtual_size'] == 1024
    assert rom['disk'].read(256) == data[:256]
    assert rom['disk'].read() == data[256:] + bytes(512)


def test_qcow_encrypted_detection_and_read_rejection(tmp_path: Path) -> None:
    path = tmp_path / 'encrypted.qcow'
    image, _ = _qcow(encryption=1)
    path.write_bytes(image)
    assert QCOW.file_match(path) is FormatMatch.FULL_MATCH
    with pytest.raises(BadHeader, match='Encrypted QCOW'):
        QCOW(path)


def test_qcow_raw_backing_file(tmp_path: Path) -> None:
    path = tmp_path / 'disk.qcow'
    image, data = _qcow(backing=b'base.raw')
    path.write_bytes(image)
    (tmp_path / 'base.raw').write_bytes(b'X' * 600)
    assert QCOW(path)['disk'].read() == data + b'X' * 88 + bytes(424)


def test_qcow_rejects_outside_l1_table(tmp_path: Path) -> None:
    path = tmp_path / 'malformed.qcow'
    image, _ = _qcow()
    struct.pack_into('>Q', image, 40, 2048)
    path.write_bytes(image)
    assert QCOW.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_qcow_converts_active_disk_to_raw_and_qcow2(tmp_path: Path) -> None:
    source = tmp_path / 'disk.qcow'
    raw = tmp_path / 'target.raw'
    target = tmp_path / 'target.qcow2'
    image, data = _qcow(compressed=True, backing=b'base.raw')
    source.write_bytes(image)
    (tmp_path / 'base.raw').write_bytes(b'P' * 1024)
    rom = QCOW(source)
    expected = data + b'P' * 512
    assert RawHardDisk.convert(rom, raw) is None
    assert QCOW2.convert(rom, target) is None
    assert raw.read_bytes() == expected
    assert QCOW2(target)['disk'].read() == expected
