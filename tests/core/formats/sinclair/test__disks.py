# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Metadata tests based on the Sinclair Wiki format references and the TeleDisk format description.'''

from io import BytesIO
from struct import pack
from typing import TYPE_CHECKING
from zlib import crc32

import pytest

from frit.core.formats.sinclair import _disks

if TYPE_CHECKING:
    from collections.abc import Callable

    from frit.core.types.file import ROBinary
    from frit.core.types.info import InfoDict


@pytest.mark.parametrize(('parse', 'image', 'message'), (
    (_disks.scl, b'BADMAGIC\0', 'Invalid SCL header'),
    (_disks.mgt, bytes(512), 'Invalid MGT disk size'),
    (_disks.img, bytes(512), 'Invalid IMG disk size'),
    (_disks.opd, bytes(256), 'Invalid Opus Discovery disk size'),
    (_disks.d40, bytes(512), 'Invalid Didaktik disk size'),
    (_disks.fdi, pack('<3sB5H', b'FDI', 0, 2, 1, 0, 21, 0) + bytes(7), 'Truncated FDI track table'),
    (_disks.udi, bytes(20), 'Invalid UDI header'),
    (_disks.udi, pack('<4sIBBBBI', b'UDI!', 16, 0, 0, 0, 0, 0) + bytes(4), 'UDI track count does not match'),
    (_disks.sad, b"Aley's disk backup" + b'\x01\x01\x01\x02' + bytes(127), 'Invalid SAD header or disk geometry'),
    (_disks.td0, bytes.fromhex('54440000150003000001912c'), 'Invalid TeleDisk header'),
    (_disks.hdf, b'RS-IDE\x1a\x12' + bytes(120), 'Invalid HDF signature or revision'),
    (_disks.hdf, b'RS-IDE\x1a\x10\x01\x7f\0' + bytes(117), 'Invalid HDF data offset or sector count'),
    (_disks.mdr, bytes(543 * 9), 'Invalid MDR cartridge length'),
    (_disks.mdr, bytes(543 * 10) + b'\x01\x01', 'Invalid MDR cartridge length'),
))
def test_invalid_disk_metadata(parse: Callable[[ROBinary, int], InfoDict], image: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse(BytesIO(image), len(image))


@pytest.mark.parametrize(('descriptor', 'size', 'message'), (
    (0, 4096, 'Missing TR-DOS volume descriptor'),
    (0x19, 4097, 'TRD size does not fit'),
    (0x19, 41 * 4096, 'TRD size does not fit'),
))
def test_trd_rejects_missing_descriptor_or_bad_size(descriptor: int, size: int, message: str) -> None:
    image = bytearray(size)
    image[0x8e3] = descriptor
    image[0x8e7] = 0x10
    with pytest.raises(ValueError, match=message):
        _disks.trd(BytesIO(image), len(image))


def test_trd_metadata_ignores_deleted_entries() -> None:
    image = bytearray(4096)
    image[:16] = b'\x01DELETEDC' + bytes(7)
    image[16:32] = b'KEPT    C' + bytes(7)
    image[0x8e3] = 0x19
    image[0x8e7] = 0x10
    metadata = _disks.trd(BytesIO(image), len(image))
    assert metadata['file_names'] == ('KEPT.C',)
    assert metadata['tracks'] == 40


def test_didaktik_metadata_without_mdos_signature() -> None:
    image = bytes(40 * 2 * 9 * 512)
    assert _disks.d40(BytesIO(image), len(image)) == {
        'tracks': 40, 'sides': 2, 'sectors_per_track': 9, 'sector_size': 512,
    }


def test_udi_weak_data_does_not_count_as_a_physical_track() -> None:
    # UDI 1.1 stores weak samples after the physical track, which has an eight-byte clock-marked MFM region.
    mfm = b'\xa1' + bytes(7)
    track = b'\x00\x08\x00' + mfm + b'\x01'
    weak = b'\x83\x09\x00\x00\x00' + mfm + b'\x01' + bytes(9)
    image = pack('<4sIBBBBI', b'UDI!', 16 + len(track) + len(weak), 1, 0, 0, 0, 0) + track + weak
    image += pack('<I', crc32(image, 0xffffffff))
    metadata = _disks.udi(BytesIO(image), len(image))
    assert metadata == {'version': '1.1', 'tracks': 1, 'sides': 1, 'track_types': (0, 0x83), 'checksum_valid': True}


def test_teledisk_comment_and_sector_without_data() -> None:
    # A comment flag in the file header and a no-data flag in the sector header.
    header = bytes.fromhex('54440000150003800001be27')
    comment = b'Label\0Second line\0'
    comment_record = pack('<HH6B', 0, len(comment), 126, 1, 12, 0, 0, 0) + comment
    track = b'\x01\0\0\0' + b'\0\0\x01\0\x20\0'
    image = header + comment_record + track + b'\xff'
    metadata = _disks.td0(BytesIO(image), len(image))
    assert metadata['comment'] == 'Label\nSecond line'
    assert metadata['tracks'] == metadata['sectors'] == 1
    assert metadata['advanced_compression'] is False


@pytest.mark.parametrize('payload', (b'\0\0', b'\x01\0\x03'))
def test_teledisk_rejects_invalid_sector_encoding(payload: bytes) -> None:
    image = bytes.fromhex('54440000150003000001902c01000000000001000000') + payload + b'\xff'
    with pytest.raises(ValueError, match='Invalid TeleDisk sector encoding'):
        _disks.td0(BytesIO(image), len(image))


def test_teledisk_advanced_compression_metadata() -> None:
    header = bytes.fromhex('74640000150003000001a84b')
    with pytest.raises(ValueError, match='Empty TeleDisk compressed stream'):
        _disks.td0(BytesIO(header), len(header))
    # The metadata reader leaves the compressed stream opaque.
    image = header + b'\xaa'
    metadata = _disks.td0(BytesIO(image), len(image))
    assert metadata['advanced_compression'] is True
    assert 'sectors' not in metadata


@pytest.mark.parametrize(('trailer', 'protected'), ((b'', False), (b'\x01\0', True)))
def test_mdr_metadata_accepts_optional_trailers(trailer: bytes, protected: bool) -> None:
    image = bytes(543 * 10) + trailer
    assert _disks.mdr(BytesIO(image), len(image)) == {
        'sectors': 10, 'write_protected': protected, 'cartridge_labels': (),
    }
