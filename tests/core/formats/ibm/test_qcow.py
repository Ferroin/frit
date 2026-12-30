# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for QCOW v1 disk images.'''

import os
import struct
import zlib

from typing import TYPE_CHECKING
lazy from gzip import compress as gzip_compress
lazy from io import BytesIO

import pytest

from frit.core.formats.ibm import pc
from frit.core.formats.ibm.pc import QCOW, QCOW2, RawHardDisk
from frit.core.rom.header.exceptions import BadHeader
from frit.core.types.format import FormatMatch
lazy from tests.helpers import require_symlinks
lazy from tests.upstream_ids import check_ids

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
    assert QCOW(path).secondary_paths == (tmp_path / 'base.raw',)


@pytest.mark.parametrize(('folder', 'unmovable'), (('', False), ('../{0}/', True), ('{1}/', True), ('{1}/../{0}/', True)))
def test_qcow_backing_paths(folder: str, unmovable: bool, tmp_path: Path) -> None:
    '''The path of a backing file MUST be normalized, and be marked if a copy would not be found.'''
    path = tmp_path / 'disk.qcow'
    base = tmp_path / 'base.raw'
    base.write_bytes(b'X' * 1024)
    # The name is stored in the space between the header and the data.
    name = f'{folder.format(tmp_path.name, tmp_path.as_posix())}base.raw'.encode()
    image, _ = _qcow()
    struct.pack_into('>QI', image, 8, len(image), len(name))
    path.write_bytes(image + name)
    rom = QCOW(path)

    assert rom.secondary_paths == (base,)
    assert rom.unmovable_paths == ({base} if unmovable else set())


@pytest.mark.skipif(os.name == 'nt', reason='Windows resolves `..` before it follows links')
@pytest.mark.parametrize('other', (True, False))
def test_qcow_backing_path_through_link(other: bool, tmp_path: Path) -> None:
    '''The path of a backing file MUST NOT be normalized if this gives another file, or none, because of a symbolic link.'''
    require_symlinks(tmp_path)
    (tmp_path / 'real' / 'sub').mkdir(parents=True)
    (tmp_path / 'link').symlink_to(tmp_path / 'real' / 'sub')
    if other:
        (tmp_path / 'base.raw').write_bytes(b'N' * 1024)
    (tmp_path / 'real' / 'base.raw').write_bytes(b'Y' * 1024)
    image, data = _qcow(backing=b'link/../base.raw')
    path = tmp_path / 'disk.qcow'
    path.write_bytes(image)
    rom = QCOW(path)

    # A copy does not have the link.
    assert rom.secondary_paths == (tmp_path / 'link' / '..' / 'base.raw',)
    assert rom.unmovable_paths == set(rom.secondary_paths)
    assert rom['disk'].read() == data + b'Y' * 512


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


@pytest.mark.parametrize(('offset', 'replacement', 'reason'), (
    (0, b'XXXX', 'signature'),
    (8, (8).to_bytes(8, 'big'), 'backing file name extent'),
))
def test_qcow_invalid_header_fields(offset: int, replacement: bytes, reason: str) -> None:
    image, _ = _qcow(backing=b'base.raw')
    image[offset:offset + len(replacement)] = replacement
    with pytest.raises(ValueError, match=reason):
        pc.read_qcow(BytesIO(image))


@pytest.mark.parametrize(('field', 'descriptor', 'reason'), (
    (128, 514, 'L2 table offset'),
    (512, 1025, 'data cluster offset'),
    (512, (1 << 63) | 1024, 'compressed QCOW cluster extent'),
))
def test_qcow_invalid_cluster_descriptors(tmp_path: Path, field: int, descriptor: int, reason: str) -> None:
    path = tmp_path / 'invalid.qcow'
    image, _ = _qcow()
    struct.pack_into('>Q', image, field, descriptor)
    path.write_bytes(image)
    with pytest.raises(ValueError, match=reason):
        QCOW(path)['disk'].read(1)


@pytest.mark.parametrize('valid_deflate', (False, True))
def test_qcow_bad_compressed_payload(tmp_path: Path, valid_deflate: bool) -> None:
    image, _ = _qcow()
    encoder = zlib.compressobj(wbits=-12)
    data = encoder.compress(b'A') + encoder.flush() if valid_deflate else b'\xff' * 8
    struct.pack_into('>Q', image, 512, (1 << 63) | (len(data) << 54) | 1024)
    image[1024:1024 + len(data)] = data
    path = tmp_path / 'compressed.qcow'
    path.write_bytes(image)
    error = 'expanded QCOW cluster size' if valid_deflate else 'Invalid compressed QCOW cluster$'
    with pytest.raises(ValueError, match=error):
        QCOW(path)['disk'].read(1)


def test_qcow_unallocated_l1_and_l2_read_backing(tmp_path: Path) -> None:
    data = b'B' * 1024
    (tmp_path / 'base.raw').write_bytes(data)
    for table in (128, 512):
        image, _ = _qcow(backing=b'base.raw')
        struct.pack_into('>Q', image, table, 0)
        path = tmp_path / f'unallocated-{table}.qcow'
        path.write_bytes(image)
        assert pc._open_backing(path, 'qcow', frozenset(), references=[]).read() == data


def test_qcow_self_backing_is_rejected(tmp_path: Path) -> None:
    image, _ = _qcow(backing=b'loop.qcow')
    path = tmp_path / 'loop.qcow'
    path.write_bytes(image)
    with pytest.raises(BadHeader, match='cyclic or too deep'):
        QCOW(path)


def test_qcow_reads_sector_aligned_allocations_in_4k_clusters(tmp_path: Path) -> None:
    path = tmp_path / 'sector-aligned.qcow'
    data = bytes(range(256)) * 16
    image = bytearray(1536) + data
    # QCOW v1 uses byte addresses. QEMU accepts sector-aligned uncompressed locations.
    struct.pack_into('>4sIQIIQBBHIQQ', image, 0, b'QFI\xfb', 1, 0, 0, 0, 8192, 12, 6, 0, 0, 48, 512)
    struct.pack_into('>Q', image, 512, 1536)
    path.write_bytes(image)
    assert QCOW(path)['disk'].read() == data + bytes(4096)


def test_qcow_backing_honors_excluded_container_formats(tmp_path: Path) -> None:
    path = tmp_path / 'disk.qcow'
    image, _ = _qcow(backing=b'base.raw.gz')
    struct.pack_into('>Q', image, 128, 0)
    path.write_bytes(image)
    data = b'X' * 1024
    encoded = gzip_compress(data, compresslevel=0, mtime=0)
    (tmp_path / 'base.raw.gz').write_bytes(encoded)
    assert QCOW(path)['disk'].read() == data
    assert QCOW(path, skip_container_formats={'gzip'})['disk'].read() == encoded[:1024]


@pytest.mark.parametrize('compressed', (False, True))
@pytest.mark.parametrize('backing', (b'', b'base.raw'))
def test_qcow_libretro_id(tmp_path: Path, compressed: bool, backing: bytes) -> None:
    '''The libretro ID MUST be the CRC32 of the file, as RetroArch does not list `.qcow` in extension_to_file_type().'''
    path = tmp_path / 'disk.qcow'
    image, _ = _qcow(compressed=compressed, backing=backing)
    path.write_bytes(image)
    (tmp_path / 'base.raw').write_bytes(b'X' * 1024)
    check_ids(QCOW(path), bytes(image))
