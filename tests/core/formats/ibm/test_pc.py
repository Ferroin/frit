# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for IBM PC disk formats.'''

import struct

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY
from frit.core.formats.ibm.pc import QCOW, QCOW2, VHD, RawHardDisk
from frit.core.rom.base import ROMFSFile, ROMFSImage
from frit.core.rom.header.exceptions import BadHeader
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path


def _raw_disk(*, status: int = 0x80, first: int = 1, count: int = 3) -> bytes:
    disk = bytearray(4 * 512)
    disk[0x1be] = status
    disk[0x1c2] = 0x06
    disk[0x1c6:0x1ca] = first.to_bytes(4, 'little')
    disk[0x1ca:0x1ce] = count.to_bytes(4, 'little')
    disk[0x1fe:0x200] = b'\x55\xaa'
    disk[-4:] = b'TEST'
    return bytes(disk)


def test_raw_hard_disk_detection_and_bytes(tmp_path: Path) -> None:
    path = tmp_path / 'hard-disk.img'
    data = _raw_disk()
    path.write_bytes(data)
    assert (RawHardDisk, FormatMatch.HEURISTIC_MATCH) in REGISTRY.detect_format(path)
    assert RawHardDisk.file_match(path, ignore_extensions=True) is FormatMatch.NO_MATCH
    rom = RawHardDisk(path)
    assert rom['disk'].read() == data
    assert rom.info['partitions'] == (frozendict(type=6, offset=512, size=1536),)


def test_raw_hard_disk_requires_partition_evidence_for_detection(tmp_path: Path) -> None:
    for name, data in (
        ('blank', bytes(512)),
        ('bad-status', _raw_disk(status=1)),
        ('invalid-first-sector', _raw_disk(first=0)),
        ('empty-partition', _raw_disk(count=0)),
        ('outside-image', _raw_disk(count=4)),
    ):
        path = tmp_path / f'{name}.raw'
        path.write_bytes(data)
        assert RawHardDisk.file_match(path) is FormatMatch.NO_MATCH
        assert RawHardDisk(path)['disk'].read() == data

    malformed = tmp_path / 'misaligned.raw'
    malformed.write_bytes(bytes(513))
    assert RawHardDisk.file_match(malformed) is FormatMatch.INVALID
    with pytest.raises(BadHeader, match='positive multiple'):
        RawHardDisk(malformed)


def _fat12_volume() -> bytes:
    volume = bytearray(16 * 512)
    volume[:3] = b'\xeb\x3c\x90'
    volume[3:0xb] = b'MSDOS5.0'
    volume[0xb:0x18] = bytes.fromhex('00020101000110001000f80100')
    volume[0x1fe:0x200] = b'\x55\xaa'
    volume[0x200:0x205] = b'\xf8\xff\xff\xff\x0f'
    volume[0x400:0x40c] = b'TEST    TXT\x20'
    volume[0x41a:0x420] = b'\x02\x00\x04\x00\x00\x00'
    volume[0x600:0x604] = b'TEST'
    return bytes(volume)


@pytest.mark.parametrize('layout', ('unpartitioned', 'primary', 'logical'))
def test_raw_hard_disk_fat_filesystem(tmp_path: Path, layout: str) -> None:
    volume = _fat12_volume()
    count = len(volume) // 512
    if layout == 'unpartitioned':
        data = volume
    else:
        partition = _raw_disk(count=count)[:512]
        if layout == 'logical':
            mbr = bytearray(_raw_disk(count=count + 1)[:512])
            mbr[0x1c2] = 0x05
            partition = bytes(mbr) + partition
        data = partition + volume
    path = tmp_path / 'fat.img'
    path.write_bytes(data)
    rom = RawHardDisk(path)
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert rom['data'] is fs
    assert rom['disk'].read() == data
    if layout != 'unpartitioned':
        assert rom['partition01'] is fs
    member = fs.children['TEST.TXT']
    assert isinstance(member, ROMFSFile)
    assert member.read() == b'TEST'


def test_qcow2_exposes_guest_filesystem(tmp_path: Path) -> None:
    volume = _fat12_volume()
    disk = _raw_disk(count=len(volume) // 512)[:512] + volume
    source = tmp_path / 'disk.img'
    target = tmp_path / 'disk.qcow2'
    source.write_bytes(disk)
    assert QCOW2.convert(RawHardDisk(source), target) is None
    rom = QCOW2(target)
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert rom['partition01'] is fs
    member = fs.children['TEST.TXT']
    assert isinstance(member, ROMFSFile)
    assert member.read() == b'TEST'
    rom['disk'].seek(0)
    assert rom['disk'].read() == disk


def test_qcow_exposes_guest_filesystem(tmp_path: Path) -> None:
    volume = _fat12_volume()
    image = bytearray(1024) + volume
    struct.pack_into('>4sIQIIQBBHIQQ', image, 0, b'QFI\xfb', 1, 0, 0, 0, len(volume), 9, 6, 0, 0, 48, 512)
    for index in range(len(volume) // 512):
        struct.pack_into('>Q', image, 512 + 8 * index, 1024 + 512 * index)
    target = tmp_path / 'volume.qcow'
    target.write_bytes(image)
    fs = QCOW(target)['fs0']
    assert isinstance(fs, ROMFSImage)
    member = fs.children['TEST.TXT']
    assert isinstance(member, ROMFSFile)
    assert member.read() == b'TEST'


def test_vhd_exposes_guest_filesystem(tmp_path: Path) -> None:
    volume = _fat12_volume()
    footer = bytearray(512)
    struct.pack_into('>8sIIQ', footer, 0, b'conectix', 2, 0x10000, 0xffff_ffff_ffff_ffff)
    struct.pack_into('>QQHBBI', footer, 0x28, len(volume), len(volume), 1, 1, 16, 2)
    struct.pack_into('>I', footer, 0x40, ~sum(footer) & 0xffff_ffff)
    target = tmp_path / 'volume.vhd'
    target.write_bytes(volume + footer)
    fs = VHD(target)['fs0']
    assert isinstance(fs, ROMFSImage)
    member = fs.children['TEST.TXT']
    assert isinstance(member, ROMFSFile)
    assert member.read() == b'TEST'
