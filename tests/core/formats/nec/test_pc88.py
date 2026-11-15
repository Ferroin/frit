# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the N88-BASIC filesystem and PC-8000 / PC-8800 D88 images.

   The N88-BASIC layout follows "PC-8801 ディスク N88-BASIC 解析マニュアル", chapter 2
   (https://archive.org/details/pc-8801-n88-disk_basic_analysis_manual): on 5.25-inch disks
   the directory is in sectors 1-12 and the three FAT copies in sectors 14-16 of track 18
   (surface 1 on double-sided disks), clusters are 8 sectors, directory entries are 16
   bytes, 00 marks deleted entries and FF the end of the directory, and FAT entries C1-C8
   mark the last cluster of a file with the low bits giving its sectors, FE reserved
   clusters, and FF free ones. The manual's diagram of the numbering of 5.25-inch clusters
   is illegible; numbering clusters as half tracks in logical track order is tested
   against the implementation.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats',
    'frit.core.formats.nec._n88',
    'frit.core.formats.nec.pc88',
    'frit.core.rom.base',
    'frit.core.rom.magnetic',
    'frit.core.types.format',
    'io',
    'pytest',
    'tests.core.formats._helpers.d88image',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY
from frit.core.formats.nec._n88 import N88File, N88Image
from frit.core.formats.nec.pc88 import PC88D88
from frit.core.rom.base import ROMFile
from frit.core.rom.magnetic import MagneticMedia
from frit.core.types.format import FormatMatch
from tests.core.formats._helpers.d88image import d88, regular

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

SECTOR: Final = 0x100
CLUSTER: Final = 8 * SECTOR


class Disk:
    '''A blank N88-BASIC disk under construction.'''
    __slots__ = ('image', 'sides', 'track', 'fat', 'entries')

    def __init__(self, sides: int = 2) -> None:
        self.sides = sides
        self.image = bytearray(40 * sides * 16 * SECTOR)
        self.track = 18 * sides + sides - 1
        self.fat = bytearray(b'\xff' * 0x100)
        self.fat[self.track * 2:self.track * 2 + 2] = b'\xfe\xfe'
        self.fat[:2] = b'\xfe\xfe'
        self.entries = bytearray(b'\xff' * 12 * SECTOR)

    def add(self, name: bytes, ext: bytes, attributes: int, clusters: list[int], last_sectors: int, data: bytes) -> None:
        for index, cluster in enumerate(clusters):
            self.fat[cluster] = clusters[index + 1] if index + 1 < len(clusters) else 0xc0 + last_sectors
            chunk = data[index * CLUSTER:(index + 1) * CLUSTER]
            self.image[cluster * CLUSTER:cluster * CLUSTER + len(chunk)] = chunk
        position = self.entries.index(b'\xff' * 16)
        self.entries[position:position + 16] = name.ljust(6) + ext.ljust(3) + bytes((attributes, clusters[0])) + bytes(5)

    def build(self, *, copies: tuple[bytes, ...] | None = None) -> bytes:
        base = self.track * 16 * SECTOR
        self.image[base:base + 12 * SECTOR] = self.entries
        for number, copy in zip((14, 15, 16), copies or (bytes(self.fat),) * 3):
            self.image[base + (number - 1) * SECTOR:base + number * SECTOR] = copy
        return bytes(self.image)


def _n88(image: bytes, sides: int = 2) -> N88Image:
    return N88Image(BytesIO(image), sides=sides)


def _read(node: object) -> bytes:
    assert isinstance(node, N88File)
    node.seek(0)
    return node.read()


def test_files() -> None:
    '''Files MUST follow their FAT chains, ending with the sectors used in their last cluster.'''
    disk = Disk()
    disk.add(b'GAME', b'BAS', 0x00, [4, 5, 9], 3, b'a' * CLUSTER * 2 + b'b' * 3 * SECTOR)
    disk.add(b'LOADER', b'', 0x80, [10], 8, b'c' * CLUSTER)
    fs = _n88(disk.build())
    assert (fs.fs_image, fs.clusters, fs.name) == (fs, 0xa0, '')
    assert list(fs.children) == ['GAME.BAS', 'LOADER']
    game = fs.children['GAME.BAS']
    assert isinstance(game, N88File)
    assert len(game._extents) == 2
    assert _read(game) == b'a' * CLUSTER * 2 + b'b' * 3 * SECTOR
    loader = fs.children['LOADER']
    assert isinstance(loader, N88File)
    assert (loader.attributes, loader.size) == (0x80, CLUSTER)


def test_single_sided() -> None:
    '''Single-sided disks MUST have their directory on track 18 of head 0.'''
    disk = Disk(sides=1)
    disk.add(b'ONE', b'', 0, [3], 1, b'z' * SECTOR)
    fs = _n88(disk.build(), sides=1)
    assert fs.clusters == 80
    assert _read(fs.children['ONE']) == b'z' * SECTOR


def test_deleted_entries() -> None:
    '''Entries starting with 00 MUST be skipped.'''
    disk = Disk()
    disk.add(b'GONE', b'', 0, [3], 1, b'')
    disk.add(b'KEPT', b'', 0, [6], 1, b'k')
    disk.entries[0] = 0
    assert list(_n88(disk.build()).children) == ['KEPT']


def test_full_directory() -> None:
    '''Directories without an end marker MUST be read in full.'''
    disk = Disk()
    for index in range(12 * 16):
        disk.entries[index * 16:(index + 1) * 16] = f'F{index:<5}'.encode('ascii') + b'   ' + bytes((0, 3)) + bytes(5)
    disk.fat[3] = 0xc1
    assert len(_n88(disk.build()).children) == 192


@pytest.mark.parametrize('fat, start', (
    ({3: 3}, 3),
    ({3: 0xb0}, 3),
    ({3: 0xc9}, 3),
    ({}, 0xa0),
))
def test_invalid_chains(fat: dict[int, int], start: int) -> None:
    '''Looping chains, invalid FAT entries, and clusters outside the disk MUST raise ValueError.'''
    disk = Disk()
    disk.entries[:16] = b'BAD      ' + bytes((0, start)) + bytes(5)
    for cluster, value in fat.items():
        disk.fat[cluster] = value
    with pytest.raises(ValueError):
        list(_n88(disk.build()).children)


def test_invalid_structures() -> None:
    '''Differing FAT copies, unreserved directory clusters, and small images MUST be rejected.'''
    disk = Disk()
    with pytest.raises(ValueError):
        _n88(disk.build(copies=(bytes(disk.fat), bytes(disk.fat), b'\0' * 0x100)))
    disk = Disk()
    disk.fat[disk.track * 2] = 0xff
    with pytest.raises(ValueError):
        _n88(disk.build())
    disk.fat[disk.track * 2] = 0xfe
    disk.fat[disk.track * 2 + 1] = 0xff
    with pytest.raises(ValueError):
        _n88(disk.build())
    with pytest.raises(ValueError):
        _n88(bytes(18 * 2 * 16 * SECTOR))


def _write(tmp_path: Path, data: bytes, name: str = 'disk.d88') -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_pc88_d88(tmp_path: Path) -> None:
    '''2D D88 images MUST be detected as PC-88 disks and expose their N88-BASIC filesystem.'''
    disk = Disk()
    disk.add(b'HELLO', b'', 0, [3], 1, b'hi')
    image = d88(regular(disk.build(), sides=2, cylinders=40, sectors=16, size=SECTOR), name=b'GAME')
    path = _write(tmp_path, image + d88([None], name=b'BLANK', media=0x00))
    assert PC88D88.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert [c.META.id for c, _ in REGISTRY.detect_format(path)] == ['nec-pc-88-d88']
    rom = PC88D88(path)
    assert rom.media == MagneticMedia.FLOPPY_525
    assert isinstance(rom.filesystems[0], N88Image)
    assert rom['data'] is rom['disk01'] is rom.filesystems[0]
    assert isinstance(rom['disk02'], ROMFile) and rom.filesystems[1] is None
    assert rom.info['disks'] == (
        {'name': 'GAME', 'media_type': '2D', 'write_protected': False, 'filesystem': 'N88-BASIC'},
        {'name': 'BLANK', 'media_type': '2D', 'write_protected': False, 'filesystem': None},
    )
    assert len(rom.disks) == 2


def test_pc88_blank_2dd(tmp_path: Path) -> None:
    '''D88 images that are neither 2D/1D nor hold an N88-BASIC filesystem MUST only match by extension.'''
    path = _write(tmp_path, d88([None], media=0x10))
    assert PC88D88.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert PC88D88(path)['data'].size == 0x2b0
    assert PC88D88.file_match(_write(tmp_path, b'\xff' * 0x2b0, 'bad.d88')) == FormatMatch.EXTENSION_MATCH
