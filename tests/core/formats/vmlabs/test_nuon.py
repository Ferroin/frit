# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for VM Labs NUON COFF, BLES, and NUONROM-DISK formats.'''

from typing import TYPE_CHECKING, Self
lazy import struct
lazy import zlib

lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.platform import Platform
from frit.core.formats.vmlabs.nuon import (
    VMLabsNUONBLES,
    VMLabsNUONBLESHeader,
    VMLabsNUONCOFF,
    VMLabsNUONCOFFHeader,
    VMLabsNUONROMDisk,
    VMLabsNUONROMDiskHeader,
)
from frit.core.types.format import FormatMatch
lazy from frit.core.rom.base import ROMFile
lazy from frit.core.rom.hash import verify_recorded_hashes
lazy from frit.core.rom.header.exceptions import BadHeader
lazy from frit.core.rom.helpers.executable.coff import COFFSection, InvalidCOFF
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.header.core import FixedHeader


def _build_nuon_coff(*, entry: int = 0x8003_0000) -> bytes:
    opt = struct.pack('>HHIIIIII', 0x010b, 1, 4, 0, 0, entry, entry, entry + 4)
    hdr = struct.pack('>HHIIIHH', 0x0120, 1, 0, 0, 0, len(opt), 0x0002)
    scn_end = len(hdr) + len(opt) + 40
    scn = struct.pack('>8sIIIIIIHHI', b'.text\x00\x00\x00', entry, entry, 4, scn_end, 0, 0, 0, 0, 0x0020)
    return hdr + opt + scn + b'\x00\x00\x00\x00'


def _build_bles(*, version: int = 1, coff_offset: int = 0x54, payload: bytes | None = None) -> bytes:
    hdr = bytearray(coff_offset)
    hdr[0:4] = b'Bles'
    struct.pack_into('>I', hdr, 0x04, version)
    struct.pack_into('>H', hdr, 0x52, coff_offset)
    return bytes(hdr) + (_build_nuon_coff() if payload is None else payload)


def _build_romdisk(*, boot_name: bytes = b'cd_app.cof', payload: bytes | None = None) -> bytes:
    body = _build_nuon_coff() if payload is None else payload
    hdr = bytearray(0x68)
    hdr[0:12] = b'NUONROM-DISK'
    struct.pack_into('>32sII', hdr, 0x40, boot_name, 0x68, len(body))
    return bytes(hdr) + body


def test_nuon_coff_detection_and_metadata(tmp_path: Path) -> None:
    path = tmp_path / 'game.cof'
    path.write_bytes(_build_nuon_coff(entry=0x8003_0010))

    assert FORMAT_REGISTRY.detect_format(path) == [(VMLabsNUONCOFF, FormatMatch.FULL_MATCH)]
    rom = VMLabsNUONCOFF(path)
    assert rom.META.platform is Platform.VM_LABS_NUON
    header = rom.headers['VM Labs NUON COFF header']
    assert header['Entry Point'].value == 0x8003_0010
    sections = header['Sections'].value
    assert isinstance(sections, tuple)
    assert len(sections) == 1


def test_nuon_bles_detection_and_metadata(tmp_path: Path) -> None:
    path = tmp_path / 'nuon.run'
    path.write_bytes(_build_bles())

    assert FORMAT_REGISTRY.detect_format(path) == [(VMLabsNUONBLES, FormatMatch.FULL_MATCH)]
    header = VMLabsNUONBLES(path).headers['VM Labs NUON BLES header']
    assert header['Version'].value == 1
    assert header['COFF Offset'].value == 0x54
    assert header['Entry Point'].value == 0x8003_0000
    sections = header['Sections'].value
    assert isinstance(sections, tuple)
    assert len(sections) == 1
    section = sections[0]
    assert isinstance(section, COFFSection)
    assert section.name == '.text'

    bad = tmp_path / 'bad_ver.run'
    bad.write_bytes(_build_bles(version=2))
    assert VMLabsNUONBLES.file_match(bad) is FormatMatch.BAD_STRUCTURE


def test_nuon_romdisk_detection_and_metadata(tmp_path: Path) -> None:
    coff_disk = tmp_path / 'coff.nuon'
    boot_payload = _build_nuon_coff()
    coff_disk.write_bytes(_build_romdisk(boot_name=b'cd_app.cof', payload=boot_payload))
    assert FORMAT_REGISTRY.detect_format(coff_disk) == [(VMLabsNUONROMDisk, FormatMatch.FULL_MATCH)]
    h_coff = VMLabsNUONROMDisk(coff_disk).headers['VM Labs NUONROM-DISK header']
    assert h_coff['Boot File'].value == 'cd_app.cof'
    assert h_coff['Boot Offset'].value == 0x68
    assert h_coff['Boot Length'].value == len(boot_payload)
    assert h_coff['Boot Format'].value == 'COFF'

    bles_disk = tmp_path / 'bles.cd'
    bles_disk.write_bytes(_build_romdisk(boot_name=b'nuon.run', payload=_build_bles()))
    assert FORMAT_REGISTRY.detect_format(bles_disk) == [(VMLabsNUONROMDisk, FormatMatch.FULL_MATCH)]
    h_bles = VMLabsNUONROMDisk(bles_disk).headers['VM Labs NUONROM-DISK header']
    assert h_bles['Boot File'].value == 'nuon.run'
    assert h_bles['Boot Format'].value == 'BLES'

    bad = tmp_path / 'bad.nuon'
    bad.write_bytes(_build_romdisk(boot_name=b'other.bin'))
    assert VMLabsNUONROMDisk.file_match(bad) is FormatMatch.BAD_STRUCTURE


def test_nuon_coff_rejects_truncated_section_table() -> None:
    with pytest.raises(BadHeader, match='COFF header or section table extends past end of file') as error:
        VMLabsNUONCOFFHeader(BytesIO(_build_nuon_coff()[:0x14]))

    assert isinstance(error.value.__cause__, InvalidCOFF)


def test_nuon_coff_rejects_changed_signature() -> None:
    class ChangingSignature(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1) -> bytes:
            # Report an M68K signature when the COFF parser probes the file again.
            if self.tell() == 0 and size == 2:
                self.write(b'\x01\x50')
                self.seek(0)
            return super().read(size)

    with pytest.raises(BadHeader, match='Expected a big-endian 0x0120 NUON COFF executable'):
        VMLabsNUONCOFFHeader(ChangingSignature(_build_nuon_coff()))


@pytest.mark.parametrize('offset', (0x53, len(_build_bles()) - 0x13), ids=('inside-header', 'short-payload'))
def test_nuon_bles_rejects_invalid_coff_offset(offset: int) -> None:
    data = bytearray(_build_bles())
    struct.pack_into('>H', data, 0x52, offset)

    with pytest.raises(BadHeader, match='NUON BLES COFF offset is out of range'):
        VMLabsNUONBLESHeader(BytesIO(data))


def test_nuon_bles_rejects_invalid_coff_payload() -> None:
    data = _build_bles(payload=_build_nuon_coff()[:0x14])

    with pytest.raises(BadHeader, match='Invalid COFF payload in NUON BLES file') as error:
        VMLabsNUONBLESHeader(BytesIO(data))

    assert isinstance(error.value.__cause__, InvalidCOFF)


def test_nuon_bles_rejects_non_nuon_coff() -> None:
    m68k_coff = b'\x01\x50' + _build_nuon_coff()[2:]

    with pytest.raises(BadHeader, match='BLES payload is not a 0x0120 NUON COFF executable'):
        VMLabsNUONBLESHeader(BytesIO(_build_bles(payload=m68k_coff)))


@pytest.mark.parametrize(('offset', 'length'), (
    pytest.param(0x67, 0x14, id='inside-header'),
    pytest.param(0x68, 0x13, id='short-payload'),
    pytest.param(0x68, len(_build_nuon_coff()) + 1, id='past-end'),
))
def test_nuon_romdisk_rejects_invalid_boot_bounds(offset: int, length: int) -> None:
    data = bytearray(_build_romdisk())
    struct.pack_into('>II', data, 0x60, offset, length)

    with pytest.raises(BadHeader, match='NUONROM-DISK boot payload offset or length is out of range'):
        VMLabsNUONROMDiskHeader(BytesIO(data))


def test_nuon_romdisk_rejects_unrecognized_boot_payload() -> None:
    with pytest.raises(BadHeader, match='NUONROM-DISK boot payload is neither COFF nor BLES'):
        VMLabsNUONROMDiskHeader(BytesIO(_build_romdisk(payload=bytes(0x14))))


@pytest.mark.parametrize(('header', 'data', 'read_offset', 'message'), (
    pytest.param(VMLabsNUONBLESHeader, _build_bles(), 0x04, 'Could not read NUON BLES header', id='bles-version'),
    pytest.param(VMLabsNUONROMDiskHeader, _build_romdisk(), 0x68, 'Could not read NUONROM-DISK header', id='romdisk-boot'),
))
def test_nuon_header_read_failure(header: type[FixedHeader], data: bytes, read_offset: int, message: str) -> None:
    class InterruptedRead(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1) -> bytes:
            if self.tell() == read_offset:
                raise OSError('Simulated read failure')
            return super().read(size)

    stream = InterruptedRead(data)
    stream.seek(1)

    with pytest.raises(BadHeader, match=message) as error:
        header(stream)

    assert isinstance(error.value.__cause__, OSError)
    assert stream.tell() == 1


@pytest.mark.parametrize(('filename', 'format_id', 'data'), (
    ('game.cof', 'vmlabs-nuon-coff', _build_nuon_coff()),
    ('nuon.run', 'vmlabs-nuon-bles', _build_bles()),
    ('game.cd', 'vmlabs-nuon-romdisk', _build_romdisk() + b'\x01\x02'),
))
def test_nuon_libretro_crc(tmp_path: Path, filename: str, format_id: str, data: bytes) -> None:
    path = tmp_path / filename
    path.write_bytes(data)

    check_ids(FORMAT_REGISTRY[format_id](path), data)


def test_nuon_libretro_crc_uses_patched_bytes(tmp_path: Path) -> None:
    data = _build_bles()
    path = tmp_path / 'nuon.run'
    path.write_bytes(data)
    patch = tmp_path / 'nuon.ips'
    patch.write_bytes(b'PATCH' + (len(data) - 1).to_bytes(3, 'big') + b'\x00\x01\x01EOF')

    rom = VMLabsNUONBLES(path, patches=(patch,))

    patched = data[:-1] + b'\x01'
    assert rom.hashes['crc32'] == f'{zlib.crc32(patched):08x}'
    check_ids(rom, patched)
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'


@pytest.mark.parametrize('in_zip', (False, True), ids=('already-computed', 'zip-recorded'))
def test_nuon_libretro_crc_reuses_whole_file_crc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_zip: bool) -> None:
    data = _build_bles()
    if in_zip:
        archive_path = tmp_path / 'game.zip'
        with ZipFile(archive_path, 'w') as archive:
            archive.writestr('nuon.run', data)
        path = archive_path / 'nuon.run'
    else:
        path = tmp_path / 'nuon.run'
        path.write_bytes(data)

    rom = VMLabsNUONBLES(path)
    if not in_zip:
        assert rom.hashes['crc32'] == f'{zlib.crc32(data):08x}'

    def unexpected_read(_part: ROMFile, _size: int = -1) -> bytes:
        pytest.fail('libretro CRC read ROM bytes despite an available CRC32')

    monkeypatch.setattr(ROMFile, 'read', unexpected_read)
    with verify_recorded_hashes(False):
        check_ids(rom, data)
