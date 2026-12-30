# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the N88-BASIC filesystem and PC-8000 / PC-8800 D88 images.

   The N88-BASIC layout follows "PC-8801 ディスク N88-BASIC 解析マニュアル", chapter 2
   (https://archive.org/details/pc-8801-n88-disk_basic_analysis_manual): on 5.25-inch disks
   the directory is in sectors 1-12 and the three FAT copies in sectors 14-16 of track 18
   (surface 1 on double-sided disks), clusters are 8 sectors, directory entries are 16
   bytes, 00 marks deleted entries and FF the end of the directory, and FAT entries C1-C8
   mark the last cluster of a file with the low bits giving its sectors, FE reserved
   clusters, and FF free ones. On 8-inch-format double-sided disks (2HD on the PC-88),
   tracks have 26 sectors, cluster numbers are the physical track × 2 + the surface, the
   directory is in sectors 1-22 and the FAT copies in sectors 24-26 of surface 0, track 35,
   and last clusters are marked C1-DA. The manual's diagram of the numbering of 5.25-inch
   clusters is illegible; numbering clusters as half tracks in logical track order is
   tested against the implementation.'''

from typing import TYPE_CHECKING, Self
lazy from io import BytesIO

import pytest

from frit.core.rom.fs.n88 import LAYOUT_1D, LAYOUT_2D, LAYOUT_2HD, N88File, N88Image, N88Layout
lazy from frit.core.formats import REGISTRY
lazy from frit.core.formats.fallback import GenericD88
lazy from frit.core.formats.nec.pc88 import PC88D88
lazy from frit.core.rom.base import ROMFile
lazy from frit.core.rom.magnetic.base import MagneticMedia
lazy from frit.core.types.format import FormatMatch
lazy from tests.core.rom.magnetic.disk.d88image import d88, regular

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

SECTOR: Final = 0x100
CLUSTER: Final = 8 * SECTOR


class Disk:
    '''A blank N88-BASIC disk under construction, in the 5.25-inch 2D or 1D layout or the 8-inch 2HD layout.'''
    __slots__ = ('image', 'sectors', 'cluster', 'track', 'directory', 'fat_sectors', 'fat', 'entries')

    def __init__(self: Self, sides: int = 2, *, eight_inch: bool = False) -> None:
        cylinders = 77 if eight_inch else 40
        self.sectors = 26 if eight_inch else 16
        self.cluster = (26 if eight_inch else 8) * SECTOR
        self.image = bytearray(cylinders * sides * self.sectors * SECTOR)
        self.track = 35 * 2 if eight_inch else 18 * sides + sides - 1
        self.directory = 22 if eight_inch else 12
        self.fat_sectors = (24, 25, 26) if eight_inch else (14, 15, 16)
        self.fat = bytearray(b'\xff' * 0x100)
        start = self.track * self.sectors * SECTOR // self.cluster
        end = (self.track + 1) * self.sectors * SECTOR // self.cluster
        self.fat[start:end] = b'\xfe' * (end - start)
        self.fat[:2] = b'\xfe\xfe'
        self.entries = bytearray(b'\xff' * self.directory * SECTOR)

    def add(self: Self, name: bytes, ext: bytes, attributes: int, clusters: list[int], last_sectors: int, data: bytes) -> None:
        for index, cluster in enumerate(clusters):
            self.fat[cluster] = clusters[index + 1] if index + 1 < len(clusters) else 0xc0 + last_sectors
            chunk = data[index * self.cluster:(index + 1) * self.cluster]
            self.image[cluster * self.cluster:cluster * self.cluster + len(chunk)] = chunk
        position = self.entries.index(b'\xff' * 16)
        self.entries[position:position + 16] = name.ljust(6) + ext.ljust(3) + bytes((attributes, clusters[0])) + bytes(5)

    def build(self: Self, *, copies: tuple[bytes, ...] | None = None) -> bytes:
        base = self.track * self.sectors * SECTOR
        self.image[base:base + len(self.entries)] = self.entries
        for number, copy in zip(self.fat_sectors, copies or (bytes(self.fat),) * 3):
            self.image[base + (number - 1) * SECTOR:base + number * SECTOR] = copy
        return bytes(self.image)


def _n88(image: bytes, layout: N88Layout = LAYOUT_2D) -> N88Image:
    return N88Image(BytesIO(image), layout)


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
    fs = _n88(disk.build(), LAYOUT_1D)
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
    for offset in (0, 1):
        disk = Disk()
        disk.fat[disk.track * 2 + offset] = 0xff
        with pytest.raises(ValueError):
            _n88(disk.build())
    with pytest.raises(ValueError):
        _n88(bytes(18 * 2 * 16 * SECTOR))


def test_2hd() -> None:
    '''2HD disks MUST use whole track sides as clusters, with the directory on track 35 and last clusters up to DA.'''
    disk = Disk(eight_inch=True)
    cluster = 26 * SECTOR
    disk.add(b'BIG', b'', 0, [4, 5], 26, b'x' * cluster + b'y' * cluster)
    disk.add(b'SMALL', b'', 0x80, [7], 3, b'z' * 3 * SECTOR)
    fs = _n88(disk.build(), LAYOUT_2HD)
    assert (fs.clusters, fs.layout) == (0x9a, LAYOUT_2HD)
    assert _read(fs.children['BIG']) == b'x' * cluster + b'y' * cluster
    assert _read(fs.children['SMALL']) == b'z' * 3 * SECTOR


def test_2hd_last_cluster_limit() -> None:
    '''Last-cluster markers beyond the sectors of a cluster MUST be rejected.'''
    disk = Disk()
    disk.add(b'BAD', b'', 0, [3], 9, b'')
    with pytest.raises(ValueError):
        list(_n88(disk.build()).children)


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
    u88_path = tmp_path / 'disk.u88'
    u88_path.write_bytes(image)
    assert PC88D88.file_match(u88_path) == FormatMatch.HEURISTIC_MATCH
    assert [c.META.id for c, _ in REGISTRY.detect_format(u88_path)] == ['nec-pc-88-d88']
    rom = PC88D88(path)
    assert GenericD88(path).filesystems[0] is not None
    assert rom.media == MagneticMedia.FLOPPY_525
    assert isinstance(rom.filesystems[0], N88Image)
    assert rom['fs0'] is rom['data'] is rom['disk01'] is rom.filesystems[0]
    assert isinstance(rom['disk02'], ROMFile) and rom.filesystems[1] is None
    assert rom.info['disks'] == (
        {'name': 'GAME', 'media_type': '2D', 'write_protected': False, 'filesystem': 'N88-BASIC'},
        {'name': 'BLANK', 'media_type': '2D', 'write_protected': False, 'filesystem': None},
    )
    assert len(rom.disks) == 2


def test_pc88_2hd(tmp_path: Path) -> None:
    '''2HD D88 images holding N88-BASIC MUST expose the filesystem.'''
    disk = Disk(eight_inch=True)
    disk.add(b'HELLO', b'', 0, [3], 1, b'hi')
    image = d88(regular(disk.build(), sides=2, cylinders=77, sectors=26, size=SECTOR), media=0x20)
    rom = PC88D88(_write(tmp_path, image))
    assert isinstance(rom['data'], N88Image)
    assert _read(rom['data'].children['HELLO']).startswith(b'hi')


def test_pc88_blank_2dd(tmp_path: Path) -> None:
    '''2DD D88 images without a recognized layout MUST use the generic fallback.'''
    disk = Disk()
    path = _write(tmp_path, d88(regular(disk.build(), sides=2, cylinders=40, sectors=16, size=SECTOR), media=0x10))
    assert PC88D88.file_match(path) == FormatMatch.NO_MATCH
    assert REGISTRY.detect_format(path) == [(GenericD88, FormatMatch.FULL_MATCH)]
    assert PC88D88(path).filesystems == (None,)
    assert PC88D88.file_match(_write(tmp_path, b'\xff' * 0x2b0, 'bad.d88')) == FormatMatch.BAD_STRUCTURE


def test_filesystem_numbering(tmp_path: Path) -> None:
    '''D88 filesystem parts MUST follow disk order and skip unrecognized disks.'''
    disk = Disk()
    image = d88(regular(disk.build(), sides=2, cylinders=40, sectors=16, size=SECTOR))
    blank = d88([None], media=0x00)
    rom = PC88D88(_write(tmp_path, blank + image + blank + image))
    assert rom['fs0'] is rom['disk02'] is rom['data']
    assert rom['fs1'] is rom['disk04']
    assert 'fs2' not in rom
    assert 'fs0' not in PC88D88(_write(tmp_path, blank))
