# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for FM Towns D88 and HDM floppy disk images.

   HDM images are raw images of 1.2 MiB 2HD disks: 77 cylinders, 2 heads, and 8 sectors of
   1024 bytes per track, as documented for the PC-98 2HD format, whose FAT has media
   descriptor FE, 1 sector per cluster, 2 sectors per FAT, and 192 root directory entries.
   FAT structures follow fatgen103 (see tests/core/formats/microsoft/helpers.py).'''

from typing import TYPE_CHECKING
lazy import hashlib

import pytest

lazy from frit.core.formats import REGISTRY
lazy from frit.core.formats.fallback import GenericD88
lazy from frit.core.formats.fujitsu.fmtowns import HDM_SIZE, FMTownsD88, FMTownsHDM
lazy from frit.core.rom.fs.fat import FATFile, FATImage
lazy from frit.core.rom.magnetic.base import MagneticMedia
lazy from frit.core.types.format import FormatMatch
lazy from tests.core.formats.microsoft.helpers import Volume, dir_entry
lazy from tests.core.rom.magnetic.disk.d88image import d88, regular, sector

if TYPE_CHECKING:
    from pathlib import Path


def _pc98(*, bpb: bool) -> bytes:
    '''Build a PC-98 2HD FAT12 volume with 1024-byte sectors holding one file.'''
    volume = Volume(total=1232, per_cluster=1, per_fat=2, root=192, media=0xfe, bpb=bpb, sector=0x400)
    volume.add_root(0, dir_entry('TOWNS', 'EXP', cluster=volume.allocate(b'towns'), size=5))
    return bytes(volume.image)


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _read(fs: FATImage | None, name: str) -> bytes:
    assert fs is not None
    node = fs.children[name]
    assert isinstance(node, FATFile)
    return node.read()


@pytest.mark.parametrize('bpb', (True, False))
def test_hdm(bpb: bool, tmp_path: Path) -> None:
    '''HDM images MUST be heuristic matches when they hold FAT, including disks without a BIOS parameter block.'''
    data = _pc98(bpb=bpb)
    path = _write(tmp_path, 'disk.hdm', data)
    assert FMTownsHDM.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert [c.META.id for c, _ in REGISTRY.detect_format(path)] == ['fujitsu-fm-towns-hdm']
    rom = FMTownsHDM(path)
    assert rom['fs0'] is rom['data'] is rom.filesystem
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data, usedforsecurity=False).hexdigest()
    assert _read(rom.filesystem, 'TOWNS.EXP') == b'towns'
    assert (rom.media, rom.info['filesystem'], rom.info['volume_label']) == (MagneticMedia.FLOPPY_35, 'FAT12', '')


def test_hdm_blank(tmp_path: Path) -> None:
    '''Blank HDM images MUST only match by extension.'''
    path = _write(tmp_path, 'disk.hdm', bytes(HDM_SIZE))
    assert FMTownsHDM.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert FMTownsHDM(path).info['filesystem'] is None


def test_d88(tmp_path: Path) -> None:
    '''2HD D88 images MUST be detected as FM Towns disks and expose their FAT filesystem.'''
    image = d88(regular(_pc98(bpb=False), sides=2, cylinders=77, sectors=8, size=0x400), media=0x20)
    image += d88((sector(0, 0, 1, b'other disk', count=1),), media=0x20)
    path = _write(tmp_path, 'disk.d88', image)
    assert FMTownsD88.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert [c.META.id for c, _ in REGISTRY.detect_format(path)] == ['fujitsu-fm-towns-d88']
    d77_path = _write(tmp_path, 'disk.d77', image)
    assert FMTownsD88.file_match(d77_path) == FormatMatch.HEURISTIC_MATCH
    assert [c.META.id for c, _ in REGISTRY.detect_format(d77_path)] == ['fujitsu-fm-towns-d88']
    assert GenericD88(path).filesystems[0] is not None
    rom = FMTownsD88(path)
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(image, usedforsecurity=False).hexdigest()
    assert isinstance(rom['data'], FATImage)
    assert rom['fs0'] is rom['data']
    assert _read(rom['data'], 'TOWNS.EXP') == b'towns'
    disks = rom.info['disks']
    assert isinstance(disks, tuple) and isinstance(disks[0], frozendict)
    assert disks[0]['filesystem'] == 'FAT'


def test_d88_fat_on_2dd(tmp_path: Path) -> None:
    '''D88 images of other densities MUST be FM Towns heuristic matches when they hold FAT.'''
    volume = Volume()
    image = d88(regular(bytes(volume.image), sides=2, cylinders=80, sectors=9, size=0x200), media=0x10)
    assert FMTownsD88.file_match(_write(tmp_path, 'disk.d88', image)) == FormatMatch.HEURISTIC_MATCH


def test_d88_without_filesystem(tmp_path: Path) -> None:
    '''2D D88 images without FAT, and disks without tracks, MUST NOT be FM Towns heuristic matches.'''
    path = _write(tmp_path, 'disk.d88', d88((sector(0, 0, 1, bytes(256), count=1),)) + d88([None]) + d88([None, sector(1, 0, 1, b'', count=1)]))
    assert FMTownsD88.file_match(path) == FormatMatch.NO_MATCH
    assert FMTownsD88(path).filesystems == (None, None, None)
