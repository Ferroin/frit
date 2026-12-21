# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Metadata tests based on the Sinclair Wiki format references and the TeleDisk format description.'''

from io import BytesIO
from struct import pack
from typing import TYPE_CHECKING
from zlib import crc32

import pytest

from frit.core.formats.sinclair import zx_spectrum

if TYPE_CHECKING:
    from collections.abc import Callable

    from frit.core.types.file import ROBinary
    from frit.core.types.info import InfoDict


@pytest.mark.parametrize(('parse', 'image', 'message'), (
    (zx_spectrum.scl_info, b'BADMAGIC\0', 'Invalid SCL header'),
    (zx_spectrum.mgt_info, bytes(512), 'Invalid MGT disk size'),
    (zx_spectrum.img_info, bytes(512), 'Invalid IMG disk size'),
    (zx_spectrum.opd_info, bytes(256), 'Invalid Opus Discovery disk size'),
    (zx_spectrum.d40_info, bytes(512), 'Invalid Didaktik disk size'),
    (zx_spectrum.fdi_info, pack('<3sB5H', b'FDI', 0, 2, 1, 0, 21, 0) + bytes(7), 'Truncated FDI track table'),
    (zx_spectrum.udi_info, bytes(20), 'Invalid UDI header'),
    (zx_spectrum.udi_info, pack('<4sIBBBBI', b'UDI!', 16, 0, 0, 0, 0, 0) + bytes(4), 'UDI track count does not match'),
    (zx_spectrum.sad_info, b"Aley's disk backup" + b'\x01\x01\x01\x02' + bytes(127), 'Invalid SAD header or disk geometry'),
    (zx_spectrum.hdf_info, b'RS-IDE\x1a\x12' + bytes(120), 'Invalid HDF signature or revision'),
    (zx_spectrum.hdf_info, b'RS-IDE\x1a\x10\x01\x7f\0' + bytes(117), 'Invalid HDF data offset or sector count'),
    (zx_spectrum.mdr_info, bytes(543 * 9), 'Invalid MDR cartridge length'),
    (zx_spectrum.mdr_info, bytes(543 * 10) + b'\x01\x01', 'Invalid MDR cartridge length'),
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
        zx_spectrum.trd_info(BytesIO(image), len(image))


def test_trd_metadata_ignores_deleted_entries() -> None:
    image = bytearray(4096)
    image[:16] = b'\x01DELETEDC' + bytes(7)
    image[16:32] = b'KEPT    C' + bytes(7)
    image[0x8e3] = 0x19
    image[0x8e7] = 0x10
    metadata = zx_spectrum.trd_info(BytesIO(image), len(image))
    assert metadata['file_names'] == ('KEPT.C',)
    assert metadata['tracks'] == 40


def test_didaktik_metadata_without_mdos_signature() -> None:
    image = bytes(40 * 2 * 9 * 512)
    assert zx_spectrum.d40_info(BytesIO(image), len(image)) == {
        'tracks': 40, 'sides': 2, 'sectors_per_track': 9, 'sector_size': 512,
    }


def test_udi_weak_data_does_not_count_as_a_physical_track() -> None:
    # UDI 1.1 stores weak samples after the physical track, which has an eight-byte clock-marked MFM region.
    mfm = b'\xa1' + bytes(7)
    track = b'\x00\x08\x00' + mfm + b'\x01'
    weak = b'\x83\x09\x00\x00\x00' + mfm + b'\x01' + bytes(9)
    image = pack('<4sIBBBBI', b'UDI!', 16 + len(track) + len(weak), 1, 0, 0, 0, 0) + track + weak
    image += pack('<I', crc32(image, 0xffffffff))
    metadata = zx_spectrum.udi_info(BytesIO(image), len(image))
    assert metadata == {'version': '1.1', 'tracks': 1, 'sides': 1, 'track_types': (0, 0x83), 'checksum_valid': True}


@pytest.mark.parametrize(('trailer', 'protected'), ((b'', False), (b'\x01\0', True)))
def test_mdr_metadata_accepts_optional_trailers(trailer: bytes, protected: bool) -> None:
    image = bytes(543 * 10) + trailer
    assert zx_spectrum.mdr_info(BytesIO(image), len(image)) == {
        'sectors': 10, 'write_protected': protected, 'cartridge_labels': (),
    }
