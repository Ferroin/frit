# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for detection and parsing of Apple II disk images, using the structures documented in helpers.py.'''

from typing import TYPE_CHECKING
lazy import hashlib

import pytest

from frit.core.rom.base import ROMFSFile, ROMMedia
from frit.core.rom.magnetic import MagneticMedia
from tests.upstream_ids import check_ids
lazy from frit.core.formats import REGISTRY
lazy from frit.core.formats.apple._filesystem import DOS13Image, DOS33Image, ProDOSFile, ProDOSImage
lazy from frit.core.formats.apple.apple2 import AppleIID13, AppleIIDOSOrder, AppleIINIB, AppleIIProDOSOrder, AppleIIWOZ
lazy from frit.core.types.format import FormatMatch

from .helpers import BLOCK, DISK_13, DISK_525, SECTOR, TRACK_13, chunk, dos13, dos33, nib, prodos, prodos_entry, put_block, swap_order, woz, woz_info

if TYPE_CHECKING:
    from pathlib import Path


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _dos_disk() -> bytes:
    return bytes(dos33((('HELLO', 0x02, (b'\x04\x00PRINT',)),)))


def _prodos_disk(blocks: int = 280) -> bytes:
    image = prodos((prodos_entry(1, 'README', key=7, eof=5),), name='DISK', blocks=blocks)
    put_block(image, 7, b'hello')
    return bytes(image)


def _detect(path: Path) -> list[str]:
    return [cls.META.id for cls, _ in REGISTRY.detect_format(path)]


def test_ids_and_aliases() -> None:
    '''Formats MUST use the agreed IDs and aliases.'''
    assert {cls.META.id: cls.META.aliases for cls in (AppleIID13, AppleIIDOSOrder, AppleIIProDOSOrder, AppleIINIB, AppleIIWOZ)} == {
        'apple-ii-d13': frozenset({'a2-d13'}),
        'apple-ii-dos-order': frozenset({'a2-do'}),
        'apple-ii-prodos-order': frozenset({'a2-po'}),
        'apple-ii-nib': frozenset({'a2-nib'}),
        'apple-ii-woz': frozenset({'a2-woz'}),
    }


@pytest.mark.parametrize('name, data, expected', (
    ('dos.dsk', _dos_disk(), 'apple-ii-dos-order'),
    ('prodos.dsk', swap_order(_prodos_disk()), 'apple-ii-dos-order'),
    ('prodos-po.dsk', _prodos_disk(), 'apple-ii-prodos-order'),
    ('dos-po.dsk', swap_order(_dos_disk()), 'apple-ii-prodos-order'),
    ('blank.dsk', bytes(DISK_525), 'apple-ii-dos-order'),
    ('dos.po', swap_order(_dos_disk()), 'apple-ii-prodos-order'),
    ('dos.do', _dos_disk(), 'apple-ii-dos-order'),
))
def test_sector_order_detection(name: str, data: bytes, expected: str, tmp_path: Path) -> None:
    '''The order of `.dsk` images MUST be found by probing for filesystems, falling back to DOS order.'''
    assert _detect(_write(tmp_path, name, data)) == [expected]


def test_heuristic_levels(tmp_path: Path) -> None:
    '''Recognized filesystems MUST give heuristic matches, and unrecognized ones extension matches.'''
    path = _write(tmp_path, 'disk.dsk', _dos_disk())
    assert AppleIIDOSOrder.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert AppleIIProDOSOrder.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert AppleIIProDOSOrder.file_match(_write(tmp_path, 'odd.po', bytes(3 * BLOCK + DISK_525))) == FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize('name, data', (('prodos-po.dsk', _prodos_disk()), ('dos.po', swap_order(_dos_disk()))))
def test_prodos_order_ids(name: str, data: bytes, tmp_path: Path) -> None:
    '''rcheevos hashes Apple II disks as a whole file, without reordering sectors, and RetroArch identifies them by the
       CRC32 of the file.'''
    check_ids(AppleIIProDOSOrder(_write(tmp_path, name, data)), data, ra_data=data)


@pytest.mark.parametrize('extension', ('d13', 'dsk'))
@pytest.mark.parametrize('release, filesystem', ((1, 'DOS 3.1'), (2, 'DOS 3.2'), (0, '13-sector Apple DOS')))
def test_d13_rom(extension: str, release: int, filesystem: str, tmp_path: Path) -> None:
    '''Both extensions MUST detect and read packed sectors with identical raw hashes.'''
    # The first file occupies 12 data sectors on one track and sector 12 on the next track.
    payload = tuple(bytes((value,)) * SECTOR for value in range(1, 14))
    data = bytes(dos13((('ACROSS TRACKS', 0x84, payload),), release=release))
    path = _write(tmp_path, f'disk.{extension}', data)
    assert _detect(path) == ['apple-ii-d13']
    assert AppleIID13.file_match(path) == FormatMatch.HEURISTIC_MATCH

    rom = AppleIID13(path)
    assert isinstance(rom.filesystem, DOS13Image)
    assert rom['fs0'] is rom['data'] is rom.filesystem
    assert rom.media == MagneticMedia.FLOPPY_525
    assert rom.info['filesystem'] == filesystem
    assert rom.info['volume_number'] == 254
    assert list(rom.filesystem.children) == ['ACROSS TRACKS']
    extracted = rom.filesystem.children['ACROSS TRACKS']
    assert isinstance(extracted, ROMFSFile)
    assert extracted.read() == b''.join(payload)
    assert rom.hashes['sha1'] == hashlib.sha1(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


@pytest.mark.parametrize('extension', ('d13', 'dsk'))
def test_d13_blank(extension: str, tmp_path: Path) -> None:
    '''A correctly sized image without a DOS filesystem MUST be readable as raw bytes.'''
    data = bytes(DISK_13)
    path = _write(tmp_path, f'blank.{extension}', data)
    assert _detect(path) == ['apple-ii-d13']
    assert AppleIID13.file_match(path) == FormatMatch.EXTENSION_MATCH
    rom = AppleIID13(path)
    assert rom.filesystem is None
    assert 'fs0' not in rom
    assert rom['data'].read() == data


@pytest.mark.parametrize('size', (DISK_13 - 1, DISK_13 + SECTOR, DISK_525))
def test_d13_wrong_size(size: int, tmp_path: Path) -> None:
    '''Autodetection MUST reject truncated, oversized, and 16-sector images as D13.'''
    path = _write(tmp_path, 'wrong.d13', bytes(size))
    assert AppleIID13.file_match(path) == FormatMatch.INVALID
    assert 'apple-ii-d13' not in _detect(path)
    assert AppleIID13(path).filesystem is None


@pytest.mark.parametrize('sector', (12, 13))
def test_d13_bad_catalog(sector: int, tmp_path: Path) -> None:
    '''A catalog loop or a reference to sector 13 MUST leave the raw image readable.'''
    data = dos13()
    link = 17 * TRACK_13 + 12 * SECTOR + 1
    data[link:link + 2] = bytes((17, sector))
    path = _write(tmp_path, 'bad.dsk', bytes(data))
    assert AppleIID13.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert AppleIID13(path).filesystem is None


def test_dos_order_rom(tmp_path: Path) -> None:
    '''DOS-order images MUST expose their DOS 3.3 filesystem as the data part.'''
    rom = AppleIIDOSOrder(_write(tmp_path, 'disk.do', _dos_disk()))
    assert isinstance(rom.filesystem, DOS33Image)
    assert rom['fs0'] is rom['data'] is rom.filesystem
    assert rom.media == MagneticMedia.FLOPPY_525
    assert list(rom.filesystem.children) == ['HELLO']
    assert rom.info['filesystem'] == 'DOS 3.3'
    assert rom.info['volume_number'] == 254


def test_dos_order_prodos_filesystem(tmp_path: Path) -> None:
    '''DOS-order images of ProDOS disks MUST expose the ProDOS filesystem.'''
    rom = AppleIIDOSOrder(_write(tmp_path, 'disk.do', swap_order(_prodos_disk())))
    assert isinstance(rom.filesystem, ProDOSImage)
    assert rom.info['volume_name'] == 'DISK'
    file = rom.filesystem.children['README']
    assert isinstance(file, ProDOSFile)
    assert file.read() == b'hello'


def test_no_filesystem(tmp_path: Path) -> None:
    '''Images without a recognized filesystem MUST keep the raw data part.'''
    rom = AppleIIDOSOrder(_write(tmp_path, 'disk.dsk', bytes(DISK_525)))
    assert rom.filesystem is None
    assert 'fs0' not in rom
    assert rom['data'].size == DISK_525
    assert rom.info['filesystem'] is None


@pytest.mark.parametrize('blocks, media', (
    (280, MagneticMedia.FLOPPY_525),
    (320, MagneticMedia.FLOPPY_525),
    (800, MagneticMedia.FLOPPY_35),
    (1600, MagneticMedia.FLOPPY_35),
    (2000, ROMMedia.UNKNOWN),
))
def test_prodos_order_media(blocks: int, media: str, tmp_path: Path) -> None:
    '''The media type of ProDOS-order images MUST be determined from their size.'''
    rom = AppleIIProDOSOrder(_write(tmp_path, 'disk.po', _prodos_disk(blocks)))
    assert rom.media == media
    assert isinstance(rom.filesystem, ProDOSImage)


def test_prodos_order_dos_filesystem(tmp_path: Path) -> None:
    '''ProDOS-order images of DOS 3.3 disks MUST expose the DOS 3.3 filesystem.'''
    rom = AppleIIProDOSOrder(_write(tmp_path, 'disk.po', swap_order(_dos_disk())))
    assert isinstance(rom.filesystem, DOS33Image)


def test_prodos_order_large_without_dos(tmp_path: Path) -> None:
    '''Images that are not whole 16-sector tracks MUST NOT be probed for DOS 3.3.'''
    rom = AppleIIProDOSOrder(_write(tmp_path, 'disk.po', bytes(800 * BLOCK + BLOCK)))
    assert rom.filesystem is None
    assert 'fs0' not in rom


def test_nib(tmp_path: Path) -> None:
    '''NIB images MUST be detected from their address fields and decoded to a filesystem.'''
    path = _write(tmp_path, 'disk.nib', nib(_dos_disk()))
    assert AppleIINIB.file_match(path) == FormatMatch.HEURISTIC_MATCH
    rom = AppleIINIB(path)
    assert isinstance(rom.filesystem, DOS33Image)
    assert rom.missing_sectors == 0
    assert rom.info['missing_sectors'] == 0
    assert list(rom.filesystem.children) == ['HELLO']


def test_nib_blank(tmp_path: Path) -> None:
    '''NIB images without address fields MUST only match by extension and have no filesystem.'''
    path = _write(tmp_path, 'disk.nib', b'\xff' * 35 * 0x1a00)
    assert AppleIINIB.file_match(path) == FormatMatch.EXTENSION_MATCH
    rom = AppleIINIB(path)
    assert rom.filesystem is None
    assert 'fs0' not in rom
    assert rom.missing_sectors is None


@pytest.mark.parametrize('version', (1, 2))
def test_woz(version: int, tmp_path: Path) -> None:
    '''WOZ images MUST be detected from their header and decoded to a filesystem.'''
    path = _write(tmp_path, 'disk.woz', woz(_dos_disk(), version=version, meta='title\tTest Disk\npublisher\tNobody\n'))
    assert AppleIIWOZ.file_match(path) == FormatMatch.FULL_MATCH
    assert _detect(path) == ['apple-ii-woz']
    rom = AppleIIWOZ(path)
    assert rom.headers['WOZ Header']['Version'].value == version
    assert rom.headers['WOZ Header']['CRC32'].valid is True
    assert isinstance(rom.filesystem, DOS33Image)
    assert rom.missing_sectors == 0
    assert rom.media == MagneticMedia.FLOPPY_525
    assert rom.woz_metadata == {'title': 'Test Disk', 'publisher': 'Nobody'}
    assert rom.woz_info['creator'] == 'frit tests'
    assert rom.woz_info['write_protected'] is True
    assert ('boot_sector_format' in rom.woz_info) == (version == 2)
    assert rom.info['woz_metadata'] == rom.woz_metadata


def test_woz_bad_crc(tmp_path: Path) -> None:
    '''WOZ images with a wrong CRC-32 MUST be partial structure matches.'''
    data = bytearray(woz(_dos_disk(), tracks=2))
    data[-1] ^= 0xff
    path = _write(tmp_path, 'disk.woz', bytes(data))
    assert AppleIIWOZ.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH


def test_woz_no_crc(tmp_path: Path) -> None:
    '''WOZ images without a CRC-32 MUST NOT have it validated.'''
    rom = AppleIIWOZ(_write(tmp_path, 'disk.woz', woz(_dos_disk(), crc=False, tracks=2)))
    assert rom.headers['WOZ Header']['CRC32'].valid is None


def test_woz_bad_magic(tmp_path: Path) -> None:
    '''Files without the WOZ magic MUST NOT match.'''
    path = _write(tmp_path, 'disk.woz', b'WOZ3' + woz(None)[4:])
    assert AppleIIWOZ.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_woz_35(tmp_path: Path) -> None:
    '''3.5-inch WOZ images MUST report their media type and are not decoded.'''
    rom = AppleIIWOZ(_write(tmp_path, 'disk.woz', woz(None, disk_type=2)))
    assert rom.media == MagneticMedia.FLOPPY_35
    assert rom.filesystem is None
    assert 'fs0' not in rom


def test_woz_unknown_disk_type_and_missing_chunks(tmp_path: Path) -> None:
    '''WOZ images with an unknown disk type or without INFO MUST report an unknown media type.'''
    assert AppleIIWOZ(_write(tmp_path, 'a.woz', woz(None, disk_type=7))).media == ROMMedia.UNKNOWN
    body = chunk(b'JUNK', bytes(0x100))
    rom = AppleIIWOZ(_write(tmp_path, 'b.woz', b'WOZ2\xff\n\r\n' + bytes(4) + body + b'TRUN\xff\xff\x00\x00'))
    assert rom.media == ROMMedia.UNKNOWN
    assert rom.woz_info == {}


def test_woz_empty_tracks(tmp_path: Path) -> None:
    '''WOZ images without decodable tracks MUST have no filesystem.'''
    rom = AppleIIWOZ(_write(tmp_path, 'disk.woz', woz(None)))
    assert rom.filesystem is None
    assert 'fs0' not in rom
    assert rom.missing_sectors is None


@pytest.mark.parametrize('version', (1, 2))
def test_woz_invalid_track_entries(version: int, tmp_path: Path) -> None:
    '''TMAP entries naming missing TRKS entries MUST be treated as empty tracks.'''
    tmap = bytearray(b'\xff' * 160)
    tmap[0] = 0xa0 if version == 2 else 3
    tmap[4] = 5
    body = chunk(b'INFO', woz_info(version)) + chunk(b'TMAP', bytes(tmap)) + chunk(b'TRKS', bytes(16))
    rom = AppleIIWOZ(_write(tmp_path, 'disk.woz', b'WOZ' + str(version).encode('ascii') + b'\xff\n\r\n' + bytes(4) + body))
    assert rom.filesystem is None
    assert 'fs0' not in rom


def test_woz_boot_format_out_of_range(tmp_path: Path) -> None:
    '''Unknown boot sector format values MUST be reported as unknown.'''
    info = bytearray(woz_info(2))
    info[0x26] = 9
    body = chunk(b'INFO', bytes(info)) + chunk(b'TMAP', b'\xff' * 160) + chunk(b'TRKS', bytes(160 * 8))
    rom = AppleIIWOZ(_write(tmp_path, 'disk.woz', b'WOZ2\xff\n\r\n' + bytes(4) + body))
    assert rom.woz_info['boot_sector_format'] == 'Unknown'
