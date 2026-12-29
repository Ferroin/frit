# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for VM Labs NUON COFF, BLES, and NUONROM-DISK formats.'''

from typing import TYPE_CHECKING
lazy import struct
lazy import zlib

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.platform import Platform
from frit.core.formats.vmlabs.nuon import VMLabsNUONBLES, VMLabsNUONCOFF, VMLabsNUONROMDisk
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _build_nuon_coff(*, entry: int = 0x8003_0000) -> bytes:
    opt = struct.pack('>HHIIIIII', 0x010b, 1, 4, 0, 0, entry, entry, entry + 4)
    hdr = struct.pack('>HHIIIHH', 0x0120, 1, 0, 0, 0, len(opt), 0x0002)
    scn_end = len(hdr) + len(opt) + 40
    scn = struct.pack('>8sIIIIIIHHI', b'.text\x00\x00\x00', entry, entry, 4, scn_end, 0, 0, 0, 0, 0x0020)
    return hdr + opt + scn + b'\x00\x00\x00\x00'


def _build_bles(*, version: int = 1, coff_offset: int = 0x54) -> bytes:
    hdr = bytearray(coff_offset)
    hdr[0:4] = b'Bles'
    struct.pack_into('>I', hdr, 0x04, version)
    struct.pack_into('>H', hdr, 0x52, coff_offset)
    return bytes(hdr) + _build_nuon_coff()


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

    bad = tmp_path / 'bad_ver.run'
    bad.write_bytes(_build_bles(version=2))
    assert VMLabsNUONBLES.file_match(bad) is FormatMatch.BAD_STRUCTURE


def test_nuon_romdisk_detection_and_metadata(tmp_path: Path) -> None:
    coff_disk = tmp_path / 'coff.nuon'
    coff_disk.write_bytes(_build_romdisk(boot_name=b'cd_app.cof'))
    assert FORMAT_REGISTRY.detect_format(coff_disk) == [(VMLabsNUONROMDisk, FormatMatch.FULL_MATCH)]
    h_coff = VMLabsNUONROMDisk(coff_disk).headers['VM Labs NUONROM-DISK header']
    assert h_coff['Boot File'].value == 'cd_app.cof'
    assert h_coff['Boot Offset'].value == 0x68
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


@pytest.mark.parametrize(('filename', 'format_id', 'data'), (
    ('game.cof', 'vmlabs-nuon-coff', _build_nuon_coff()),
    ('nuon.run', 'vmlabs-nuon-bles', _build_bles()),
    ('game.cd', 'vmlabs-nuon-romdisk', _build_romdisk() + b'\x01\x02'),
))
def test_nuon_libretro_crc(tmp_path: Path, filename: str, format_id: str, data: bytes) -> None:
    path = tmp_path / filename
    path.write_bytes(data)

    check_ids(FORMAT_REGISTRY[format_id](path), data)


def test_nuon_libretro_crc_uses_unpatched_bytes(tmp_path: Path) -> None:
    data = _build_bles()
    path = tmp_path / 'nuon.run'
    path.write_bytes(data)
    patch = tmp_path / 'nuon.ips'
    patch.write_bytes(b'PATCH' + (len(data) - 1).to_bytes(3, 'big') + b'\x00\x01\x01EOF')

    rom = VMLabsNUONBLES(path, patches=(patch,))

    patched = data[:-1] + b'\x01'
    assert rom.hashes['crc32'] == f'{zlib.crc32(patched):08x}'
    check_ids(rom, data)
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
