# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for detection and parsing of MSX cartridge, cassette, floppy disk, and hard disk images.

   Structures are those documented in helpers.py. The mapper guess for MegaROMs is a
   heuristic without an authoritative description; its tie-breaking order is tested
   against the implementation.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats',
    'frit.core.formats.microsoft.msx',
    'frit.core.rom.base',
    'frit.core.rom.fs.fat',
    'frit.core.rom.magnetic',
    'frit.core.types.format',
    'io',
    'pytest',
    'tests.core.formats.microsoft.helpers',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY
from frit.core.formats.microsoft.msx import MSXCartridge, MSXCassette, MSXDisk, MSXHardDisk, guess_mapper, partitions
from frit.core.rom.base import ROMFile, ROMMedia
from frit.core.rom.fs.fat import FATImage
from frit.core.rom.magnetic import MagneticMedia
from frit.core.types.format import FormatMatch

from .helpers import SECTOR, Volume, cartridge, cas_file, dir_entry, floppy, mbr

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.core.types.info import InfoProp


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _detect(path: Path) -> list[str]:
    return [cls.META.id for cls, _ in REGISTRY.detect_format(path)]


def _hdd_volume(total: int = 4096) -> bytearray:
    volume = Volume(total=total, per_cluster=4, per_fat=4, root=512, media=0xf8)
    volume.add_root(0, dir_entry('AUTOEXEC', 'BAT', cluster=volume.allocate(b'REM'), size=3))
    return volume.image


def _partitions(rom: MSXHardDisk) -> list[frozendict[str | int, InfoProp]]:
    table = rom.info['partitions']
    assert isinstance(table, tuple)
    entries = [entry for entry in table if isinstance(entry, frozendict)]
    assert len(entries) == len(table)
    return entries


def test_ids_and_aliases() -> None:
    '''Formats MUST use the agreed IDs and aliases.'''
    assert {cls.META.id: cls.META.aliases for cls in (MSXCartridge, MSXCassette, MSXDisk, MSXHardDisk)} == {
        'microsoft-msx-cartridge': frozenset({'msx-cartridge'}),
        'microsoft-msx-cas': frozenset({'msx-cas'}),
        'microsoft-msx-disk': frozenset({'msx-disk'}),
        'microsoft-msx-hdd': frozenset({'msx-hdd'}),
    }


@pytest.mark.parametrize('offset', (0, 0x4000))
def test_cartridge(offset: int, tmp_path: Path) -> None:
    '''Cartridges MUST be detected from a header at the start or 16 KiB in, and plain ROMs MUST have no mapper.'''
    path = _write(tmp_path, 'game.rom', cartridge(0xc000, offset=offset, statement=0x4100, device=0x4200, text=0x8000))
    assert MSXCartridge.file_match(path) == FormatMatch.FULL_MATCH
    assert _detect(path) == ['microsoft-msx-cartridge']
    rom = MSXCartridge(path)
    header = rom.headers['MSX Cartridge Header']
    assert (header.offset, header['Init'].value, header['Text'].value) == (offset, 0x4010, 0x8000)
    assert (rom.mapper, rom.info['mapper'], rom.media) == ('None', 'None', ROMMedia.CARTRIDGE)


@pytest.mark.parametrize('init, device, text', (
    (0x3fff, 0, 0),
    (0xc000, 0, 0),
    (0x4010, 0x2000, 0),
    (0, 0, 0),
))
def test_cartridge_invalid_header(init: int, device: int, text: int, tmp_path: Path) -> None:
    '''Headers with addresses outside pages 1 and 2, or with no entry point, MUST NOT match.'''
    path = _write(tmp_path, 'game.rom', cartridge(0x4000, init=init, device=device, text=text))
    assert MSXCartridge.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_basic_cartridge(tmp_path: Path) -> None:
    '''BASIC cartridges with only a text address MUST match.'''
    assert MSXCartridge.file_match(_write(tmp_path, 'b.rom', cartridge(0x4000, init=0, text=0x8010))) == FormatMatch.FULL_MATCH


@pytest.mark.parametrize('writes, mapper', (
    ((0x6000, 0x6800, 0x7000, 0x7800), 'ASCII 8'),
    ((0x6000, 0x77ff, 0x77ff), 'ASCII 16'),
    ((0x5000, 0x7000, 0x9000, 0xb000), 'Konami SCC'),
    ((0x4000, 0x8000, 0xa000), 'Konami'),
    ((0x6000,), 'ASCII 8'),
    ((), 'Unknown'),
))
def test_mapper_guess(writes: tuple[int, ...], mapper: str, tmp_path: Path) -> None:
    '''MegaROM mappers MUST be guessed from `LD (nn),A` writes to bank switching addresses.'''
    code = b''.join(b'\x32' + address.to_bytes(2, 'little') for address in writes)
    assert guess_mapper(code) == mapper
    rom = MSXCartridge(_write(tmp_path, 'mega.rom', cartridge(0x20000, body=code)))
    assert rom.mapper == mapper


def test_cassette(tmp_path: Path) -> None:
    '''CAS images MUST be detected from the block header and expose their files.'''
    path = _write(tmp_path, 'game.cas', cas_file(0xd3, 'GAME', b'\x01\x02'))
    assert MSXCassette.file_match(path) == FormatMatch.FULL_MATCH
    rom = MSXCassette(path)
    assert rom['fs0'] is rom['data'] is rom.filesystem
    assert (rom.media, rom.info['files']) == (MagneticMedia.COMPACT_CASSETTE, ('GAME',))
    assert MSXCassette.file_match(_write(tmp_path, 'bad.cas', bytes(16))) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('ext', ('.dsk', '.di1', '.di2', '.360', '.720'))
def test_floppy(ext: str, tmp_path: Path) -> None:
    '''Floppy images MUST be heuristic matches when they hold FAT12, and expose the filesystem.'''
    path = _write(tmp_path, f'disk{ext}', bytes(floppy((('HELLO', 'BAS', b'10 END'),), Volume(label='GAMEDISK'))))
    assert MSXDisk.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert _detect(path) == ['microsoft-msx-disk']
    rom = MSXDisk(path)
    assert isinstance(rom.filesystem, FATImage)
    assert rom['fs0'] is rom['data'] is rom.filesystem
    assert rom.media == MagneticMedia.FLOPPY_35
    assert (rom.info['filesystem'], rom.info['volume_label'], rom.info['oem_name'], rom.info['media_descriptor']) == \
        ('FAT12', 'GAMEDISK', 'MSX_04', 0xf9)


def test_floppy_without_bpb(tmp_path: Path) -> None:
    '''Early MSX-DOS disks without a BIOS parameter block MUST be read using their media descriptor.'''
    volume = Volume(total=720, per_cluster=2, per_fat=2, root=112, media=0xf8, bpb=False)
    rom = MSXDisk(_write(tmp_path, 'disk.dsk', bytes(volume.image)))
    assert rom.filesystem is not None and not rom.filesystem.has_bpb


@pytest.mark.parametrize('ext', ('.dsk', '.di1', '.di2', '.360', '.720'))
def test_floppy_blank(ext: str, tmp_path: Path) -> None:
    '''Blank 720 KiB images MUST be detected as MSX floppies by extension only.'''
    path = _write(tmp_path, f'blank{ext}', bytes(1440 * SECTOR))
    assert MSXDisk.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert _detect(path) == ['microsoft-msx-disk']
    rom = MSXDisk(path)
    assert (rom.filesystem, rom.info['filesystem']) == (None, None)


def test_hdd_unpartitioned(tmp_path: Path) -> None:
    '''Hard disk images holding a single FAT volume MUST expose it as the data part and the only partition.'''
    path = _write(tmp_path, 'hdd.dsk', bytes(_hdd_volume()))
    assert MSXHardDisk.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert _detect(path) == ['microsoft-msx-hdd']
    rom = MSXHardDisk(path)
    assert rom.media == MagneticMedia.HARD_DISK
    assert rom['fs0'] is rom['data'] is rom['partition01'] is rom.filesystems[0]
    assert rom.info['partitions'] == ({
        'type': 0, 'offset': 0, 'size': 4096 * SECTOR, 'filesystem': 'FAT12', 'volume_label': '', 'oem_name': 'MSX_04',
        'media_descriptor': 0xf8,
    },)


def test_hdd_partitioned(tmp_path: Path) -> None:
    '''Primary and logical MBR partitions MUST be exposed, with filesystems where recognized.'''
    volume = bytes(_hdd_volume())
    sectors = len(volume) // SECTOR
    image = bytearray((2 * sectors + 103) * SECTOR)
    extended = 1 + sectors
    image[:SECTOR] = mbr(((0x06, 1, sectors), (0x05, extended, sectors * 2), (0x83, 0, 0)))
    image[SECTOR:SECTOR + len(volume)] = volume
    # First EBR: a logical partition with an unknown type, then the next EBR.
    image[extended * SECTOR:(extended + 1) * SECTOR] = mbr(((0x83, 1, 50), (0x05, 51, 60)))
    image[(extended + 51) * SECTOR:(extended + 52) * SECTOR] = mbr(((0x04, 1, 8),))
    rom = MSXHardDisk(_write(tmp_path, 'hdd.dsk', bytes(image)))
    assert [p['type'] for p in _partitions(rom)] == [0x06, 0x83, 0x04]
    assert rom['fs0'] is rom['data'] is rom['partition01']
    assert isinstance(rom['partition02'], ROMFile) and rom['partition02'].size == 50 * SECTOR
    assert rom.filesystems[1:] == (None, None)


def test_hdd_no_filesystem(tmp_path: Path) -> None:
    '''Hard disk images without a FAT volume MUST only match by extension.'''
    image = bytearray(4096 * SECTOR)
    image[:SECTOR] = mbr(((0x83, 1, 100),))
    path = _write(tmp_path, 'hdd.dsk', bytes(image))
    assert MSXHardDisk.file_match(path) == FormatMatch.EXTENSION_MATCH
    rom = MSXHardDisk(path)
    assert rom['data'].size == len(image)
    assert _partitions(rom)[0]['filesystem'] is None


def _table(sector: bytes, size: int = 0x10000) -> tuple[tuple[int, int, int], ...] | None:
    return partitions(BytesIO(sector.ljust(size, b'\0')))


def test_partitions_invalid() -> None:
    '''Sectors without a signature, with an invalid status, or without partitions MUST NOT be read as an MBR.'''
    assert _table(bytes(SECTOR)) is None
    assert _table(mbr(((6, 1, 1),), status=0x12)) is None
    assert _table(mbr(())) is None
    assert _table(b'\0' * 16, 16) is None


def test_extended_chain_errors() -> None:
    '''Extended partition chains MUST stop at loops, invalid sectors, and the end of the image.'''
    looping = bytearray(mbr(((0x0f, 1, 10),)).ljust(4 * SECTOR, b'\0'))
    looping[SECTOR:2 * SECTOR] = mbr(((0x01, 1, 1), (0x0f, 0, 1)))
    assert partitions(BytesIO(bytes(looping))) == ((0x01, 2 * SECTOR, SECTOR),)
    bad_status = bytearray(looping)
    bad_status[SECTOR:2 * SECTOR] = mbr(((0x01, 1, 1),), status=0x12)
    assert partitions(BytesIO(bytes(bad_status))) == ()
    unsigned = bytearray(looping)
    unsigned[2 * SECTOR - 2:2 * SECTOR] = b'\0\0'
    assert partitions(BytesIO(bytes(unsigned))) == ()
    assert partitions(BytesIO(mbr(((0x05, 100, 10),)))) == ()


def test_hdd_filesystem_numbering(tmp_path: Path) -> None:
    '''Filesystem numbering MUST skip unknown partitions and follow their order.'''
    volume = bytes(_hdd_volume())
    sectors = len(volume) // SECTOR
    image = bytearray((2 * sectors + 2) * SECTOR)
    image[:SECTOR] = mbr(((0x83, 1, 1), (0x06, 2, sectors), (0x06, 2 + sectors, sectors)))
    image[2 * SECTOR:(2 + sectors) * SECTOR] = volume
    image[(2 + sectors) * SECTOR:] = volume
    rom = MSXHardDisk(_write(tmp_path, 'hdd.dsk', bytes(image)))
    assert rom['fs0'] is rom['partition02'] is rom['data']
    assert rom['fs1'] is rom['partition03']
    assert 'fs2' not in rom
