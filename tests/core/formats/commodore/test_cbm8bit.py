# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for formats shared by the Commodore 8-bit computers.

   Synthetic PRG files follow the VICE file formats specification: a 2-byte
   little-endian load address followed by the program data. Synthetic disk
   images are built by `tests.core.formats.commodore.helpers.cbm_disk`.'''

import io
import struct

from functools import partial
from typing import TYPE_CHECKING, cast

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.platform import Platform
from frit.core.rom.base import ROMFSFile
from frit.core.rom.fs.access import list_entries, resolve_path, stat_entry
from frit.core.types.format import FormatMatch
from tests.core.formats.commodore.helpers import (
    DiskFile,
    FDPartition,
    TapeFile,
    cbm_disk,
    cmd_fd,
    csw,
    g64,
    gcr_sector,
    gcr_tracks,
    nib,
    p64,
    p64_chunk,
    p64_track,
    rom_tape_pulses,
    rotate_bits,
    t64,
    tap,
)
from tests.upstream_ids import check_ids
lazy from frit.core.formats.commodore import cbm8bit
lazy from frit.core.formats.commodore.cbm8bit import (
    CBMCSW,
    CBMD1M,
    CBMD2M,
    CBMD4M,
    CBMD64,
    CBMD71,
    CBMD80,
    CBMD81,
    CBMD82,
    CBMG64,
    CBMG71,
    CBMNBZ,
    CBMNIB,
    CBMP64,
    CBMT64,
    CBMTAP,
    CBMX64,
    CBMDOSImage,
    CBMProgram,
)
lazy from frit.core.formats.sinclair.zx_spectrum import CSW as SpectrumCSW

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from frit.core.formats.commodore.cbm8bit import Geometry, _CBMDisk, _GCRDisk


@pytest.mark.parametrize('load, kind', (
    (0x0801, 'BASIC (C64)'),
    (0x1001, 'BASIC (Plus/4, C16, or unexpanded VIC-20)'),
    (0x1c01, 'BASIC (C128)'),
))
def test_prg_basic(load: int, kind: str, tmp_path: Path) -> None:
    '''PRG files loading at the start of BASIC memory MUST match heuristically and report their load address.'''
    data = load.to_bytes(2, 'little') + bytes((0x0b, 0x08, 0x0a, 0x00, 0x9e, 0x32, 0x30, 0x36, 0x31, 0, 0, 0))
    path = tmp_path / 'game.prg'
    path.write_bytes(data)

    assert CBMProgram.file_match(path) == FormatMatch.HEURISTIC_MATCH
    rom = CBMProgram(path)
    header = rom.headers['Program Header']
    assert header['Load Address'].value == load
    assert header['Program Type'].value == kind
    assert rom.META.platform == Platform.COMMODORE_8BIT
    check_ids(rom, data, ra_data=data)


def test_prg_machine_code(tmp_path: Path) -> None:
    '''PRG files loading elsewhere MUST only match by extension.'''
    path = tmp_path / 'code.prg'
    path.write_bytes(b'\x00\xc0' + bytes(0x100))
    assert CBMProgram.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert CBMProgram(path).headers['Program Header']['Program Type'].value == 'Machine code or data'


def test_prg_fills_memory(tmp_path: Path) -> None:
    '''Programs that end exactly at the top of the address space MUST match.'''
    path = tmp_path / 'top.prg'
    path.write_bytes(b'\x00\xff' + bytes(0x100))
    assert CBMProgram.file_match(path) == FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize('name, data, ignore, expected', (
    ('game.bin', b'\x01\x08' + bytes(16), False, FormatMatch.NO_MATCH),
    ('game.prg', b'\x01\x08' + bytes(16), True, FormatMatch.NO_MATCH),
    ('game.prg', b'\x01\x08', False, FormatMatch.INVALID),
    ('game.prg', b'\x01\xff' + bytes(0x100), False, FormatMatch.BAD_STRUCTURE),
))
def test_prg_rejected(name: str, data: bytes, ignore: bool, expected: FormatMatch, tmp_path: Path) -> None:
    '''PRG files MUST NOT match without the extension, when too short, or when overrunning the address space.'''
    path = tmp_path / name
    path.write_bytes(data)
    assert CBMProgram.file_match(path, ignore_extensions=ignore) == expected


def test_prg_detection_shares_extension(tmp_path: Path) -> None:
    '''Registry detection MUST prefer the Commodore PRG format for BASIC programs and the GEMDOS format for its header.'''
    basic = tmp_path / 'basic.prg'
    basic.write_bytes(b'\x01\x08' + bytes(16))
    assert FORMAT_REGISTRY.detect_format(basic)[0] == (CBMProgram, FormatMatch.HEURISTIC_MATCH)

    gemdos = tmp_path / 'gemdos.prg'
    gemdos.write_bytes(struct.pack('>HIIIIIIH', 0x601a, 4, 0, 0, 0, 0, 0, 0) + bytes(4))
    assert FORMAT_REGISTRY.detect_format(gemdos)[0][0].META.id == 'atari-st-gemdos'


_PROGRAM: bytes = b'\x01\x08' + bytes(range(256)) * 3
_FILES: tuple[DiskFile, ...] = (
    DiskFile(b'GAME', _PROGRAM),
    DiskFile(b'NOTES', b'HELLO', kind=0x81),
    DiskFile(b'EMPTY', b'', kind=0xc3),
)


def _fs(rom: _CBMDisk | _GCRDisk) -> CBMDOSImage:
    assert rom.filesystem is not None
    return rom.filesystem


def _files(rom: _CBMDisk | _GCRDisk) -> dict[str, bytes]:
    files = {}
    for filename, child in _fs(rom).children.items():
        assert isinstance(child, ROMFSFile)
        files[filename] = child.read()
    return files


@pytest.mark.parametrize('tracks, errors', ((35, False), (35, True), (40, False), (40, True), (42, False), (42, True)))
def test_d64_valid(tracks: int, errors: bool, tmp_path: Path) -> None:
    '''D64 images of every track count, with or without error bytes, MUST match and report their header.'''
    geometry = {35: cbm8bit.D64_35, 40: cbm8bit.D64_40, 42: cbm8bit.D64_42}[tracks]
    data = bytes(cbm_disk(geometry, _FILES))
    if errors:
        data += bytes((1,)) * (geometry.sectors - 2) + b'\x05\x00'
    path = tmp_path / 'disk.d64'
    path.write_bytes(data)

    assert CBMD64.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert CBMD64.file_match(path, ignore_extensions=True) == FormatMatch.HEURISTIC_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMD64, FormatMatch.HEURISTIC_MATCH)

    rom = CBMD64(path)
    assert rom.info['tracks'] == tracks
    assert rom.info['error_sectors'] == (1 if errors else 0)
    assert rom.info['disk_name'] == 'TEST DISK'
    assert rom.info['disk_id'] == '01'
    assert rom.info['dos_type'] == '2A'
    assert rom.info['filesystem'] == 'CBM DOS (1541)'
    assert rom.META.platform == Platform.COMMODORE_8BIT
    assert _files(rom) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}
    assert rom['data'] is rom['fs0']
    assert dict(_fs(rom).children['EMPTY.usr'].metadata) == {
        'file_type': 'USR', 'closed': True, 'locked': True, 'blocks': 1,
    }
    check_ids(rom, data, ra_data=data)


def test_d64_long_directory(tmp_path: Path) -> None:
    '''Directories spanning several sectors MUST be followed when probing the disk.'''
    path = tmp_path / 'disk.d64'
    path.write_bytes(cbm_disk(cbm8bit.D64_35, [DiskFile(b'FILE', bytes((n,))) for n in range(20)]))
    assert CBMD64.file_match(path) == FormatMatch.HEURISTIC_MATCH


def test_d64_disk_name_escaped(tmp_path: Path) -> None:
    '''Disk names MUST be escaped like path components, so names of `..` are not used literally.'''
    path = tmp_path / 'disk.d64'
    path.write_bytes(cbm_disk(cbm8bit.D64_35, disk_name=b'..'))
    assert CBMD64(path).info['disk_name'] == '%2E%2E'
    other = tmp_path / 'other.d64'
    other.write_bytes(cbm_disk(cbm8bit.D64_35, disk_name=b'A/B%\x93'))
    assert CBMD64(other).info['disk_name'] == 'A%2FB%25%93'


@pytest.mark.parametrize('change, expected', (
    ((0xa5, b'\x00\x00'), FormatMatch.EXTENSION_MATCH),
    ((0x00, b'\x12\x01'), FormatMatch.EXTENSION_MATCH),
    ((0x00, b'\x30\x00'), FormatMatch.EXTENSION_MATCH),
))
def test_d64_unrecognized_filesystem(change: tuple[int, bytes], expected: FormatMatch, tmp_path: Path) -> None:
    '''D64 images without a DOS type or with a broken directory chain MUST only match by extension and report no header.'''
    image = cbm_disk(cbm8bit.D64_35)
    offset, value = change
    base = cbm8bit.D64_35.offset(18, 0 if offset else 1)
    image[base + offset:base + offset + 2] = value
    path = tmp_path / 'disk.d64'
    path.write_bytes(image)
    assert CBMD64.file_match(path) == expected
    rom = CBMD64(path)
    assert 'disk_name' not in rom.info
    assert rom.filesystem is None
    assert 'fs0' not in rom


@pytest.mark.parametrize('size, expected', ((174848 + 1, FormatMatch.INVALID), (174848 - 256, FormatMatch.INVALID)))
def test_d64_rejected_sizes(size: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''Files whose size is not one of the D64 layouts MUST NOT match.'''
    path = tmp_path / 'disk.d64'
    path.write_bytes(bytes(cbm_disk(cbm8bit.D64_35)).ljust(size, b'\0')[:size])
    assert CBMD64.file_match(path) == expected


def test_d64_invalid_size_on_load(tmp_path: Path) -> None:
    '''Loading a file whose size is not a D64 layout MUST fail.'''
    path = tmp_path / 'disk.d64'
    path.write_bytes(bytes(cbm_disk(cbm8bit.D64_35)) + bytes(1))
    with pytest.raises(ValueError, match='not a valid size'):
        CBMD64(path)


def test_truncated_sector_data() -> None:
    '''Sector data cut short MUST NOT be probed as a Commodore DOS disk.'''
    data = io.BytesIO(bytes(cbm_disk(cbm8bit.D64_35))[:cbm8bit.D64_35.offset(18, 1)])
    assert not cbm8bit.probe_cbmdos(data, cbm8bit.D64_35)


def test_d64_duplicate_names(tmp_path: Path) -> None:
    '''Files with the same name and type MUST be disambiguated in directory order.'''
    path = tmp_path / 'disk.d64'
    path.write_bytes(cbm_disk(cbm8bit.D64_35, [DiskFile(b'FILE', bytes((n,))) for n in range(20)]))
    rom = CBMD64(path)
    assert list(_fs(rom).children) == ['FILE.prg'] + [f'FILE.prg~{n}' for n in range(2, 21)]
    assert _files(rom)['FILE.prg~20'] == b'\x13'


def test_d64_file_names_escaped(tmp_path: Path) -> None:
    '''Bytes that cannot appear in paths MUST be escaped in file names, and names of `..` MUST NOT be used literally.'''
    path = tmp_path / 'disk.d64'
    path.write_bytes(cbm_disk(cbm8bit.D64_35, [DiskFile(b'A/B%\x93', b'1'), DiskFile(b'..', b'2', kind=0x81)]))
    assert list(_fs(CBMD64(path)).children) == ['A%2FB%25%93.prg', '%2E%2E.seq']


def test_d64_broken_files_skipped(tmp_path: Path) -> None:
    '''Files whose sector chains loop or leave the disk MUST be left out of the filesystem.'''
    image = cbm_disk(cbm8bit.D64_35, (DiskFile(b'LOOP', bytes(600)), DiskFile(b'OUT', b'X'), DiskFile(b'OK', b'Y')))
    loop = cbm8bit.D64_35.offset(1, 2)
    image[loop:loop + 2] = b'\x01\x00'
    out = cbm8bit.D64_35.offset(1, 3)
    image[out:out + 2] = b'\x24\x00'
    path = tmp_path / 'disk.d64'
    path.write_bytes(image)
    assert list(_fs(CBMD64(path)).children) == ['OK.prg']


def test_d64_special_entries(tmp_path: Path) -> None:
    '''REL files MUST report their record length and partitions MUST expose their contiguous sectors.'''
    image = cbm_disk(cbm8bit.D64_35, (DiskFile(b'RECORDS', b'R' * 10, kind=0x84), DiskFile(b'PART', b'', kind=0x85)))
    entries = cbm8bit.D64_35.offset(18, 1)
    image[entries + 0x17] = 64
    image[entries + 0x23:entries + 0x25] = b'\x05\x00'
    image[entries + 0x3e:entries + 0x40] = b'\x02\x00'
    start = cbm8bit.D64_35.offset(5, 0)
    image[start:start + 512] = bytes(range(256)) * 2
    big = bytearray(image)
    big[entries + 0x3e:entries + 0x40] = b'\xff\x02'
    path = tmp_path / 'disk.d64'
    path.write_bytes(image)

    rom = CBMD64(path)
    fs = _fs(rom)
    assert fs.fs_image is fs
    assert fs.geometry is cbm8bit.D64_35
    assert fs.name == 'TEST DISK'
    assert fs.children['RECORDS.rel'].metadata['record_length'] == 64
    assert _files(rom)['PART.cbm'] == bytes(range(256)) * 2

    # A separate file keeps the cached contents of the first image from being reused.
    big_path = tmp_path / 'big.d64'
    big_path.write_bytes(big)
    assert list(_fs(CBMD64(big_path)).children) == ['RECORDS.rel']


def test_d64_filesystem_access(tmp_path: Path) -> None:
    '''Files MUST be reachable through the virtual root and support seeking, with the raw image left intact.'''
    data = bytes(cbm_disk(cbm8bit.D64_35, _FILES))
    path = tmp_path / 'disk.d64'
    path.write_bytes(data)
    rom = CBMD64(path)

    _, root = resolve_path(rom, 'fs0')
    assert list_entries('fs0', root) == [
        {'name': 'GAME.prg', 'type': 'file'},
        {'name': 'NOTES.seq', 'type': 'file'},
        {'name': 'EMPTY.usr', 'type': 'file'},
    ]
    _, node = resolve_path(rom, 'fs0/GAME.prg')
    assert isinstance(node, ROMFSFile)
    assert node.size == len(_PROGRAM)
    assert node.seek(300) == 300
    assert node.read(4) == _PROGRAM[300:304]
    assert node.seek(-2, 2) == len(_PROGRAM) - 2
    assert node.read() == _PROGRAM[-2:]
    assert stat_entry('GAME.prg', node) == {
        'name': 'GAME.prg', 'type': 'file', 'size': len(_PROGRAM),
        'file_type': 'PRG', 'closed': True, 'locked': False, 'blocks': 4,
    }
    assert rom['raw'].read() == data



def _x64(device: int = 1, tracks: int = 35, sides: int = 0, errors: int = 0, description: bytes = b'TEST IMAGE') -> bytes:
    '''Build an X64 header following the X64 chapter of the VICE file formats specification.'''
    return (
        b'C\x15Ad\x01\x02' + bytes((device, tracks, sides, errors)) + bytes(0x16)
        + description.ljust(0x1f, b'\0') + b'\0'
    )


@pytest.mark.parametrize('device, tracks, sides, geometry, name', (
    (0x01, 35, 0, 'D64_35', '1541'),
    (0x01, 40, 0, 'D64_40', '1541'),
    (0x00, 0, 0, 'D64_42', '1540'),
    (0x05, 35, 0, 'D64_35', '1571'),
    (0x05, 35, 1, 'D71', '1571'),
    (0x08, 80, 0, 'D81', '1581'),
    (0x20, 77, 0, 'D80', '8050'),
    (0x31, 77, 1, 'D82', '8250'),
))
def test_x64_valid(device: int, tracks: int, sides: int, geometry: str, name: str, tmp_path: Path) -> None:
    '''X64 images MUST match fully and report their header, using the layout of their drive type.'''
    layout = getattr(cbm8bit, geometry)
    data = _x64(device, tracks, sides) + bytes(cbm_disk(layout, _FILES, reserved=(38,) if layout.drive in ('8050', '8250') else ()))
    path = tmp_path / 'disk.x64'
    path.write_bytes(data)

    assert CBMX64.file_match(path) == FormatMatch.FULL_MATCH
    assert CBMX64.file_match(path, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMX64, FormatMatch.FULL_MATCH)

    rom = CBMX64(path)
    header = rom.headers['X64 Header']
    assert header['Version'].value == '1.02'
    assert header['Device Type'].value == name
    assert header['Description'].value == 'TEST IMAGE'
    assert rom.info['tracks'] == len(layout.tracks)
    assert rom.info['error_sectors'] == 0
    assert rom.info['filesystem'] == f'CBM DOS ({layout.drive})'
    assert rom.info['disk_name'] == 'TEST DISK'
    assert rom['data'] is rom['fs0']
    assert _files(rom) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}
    check_ids(rom, data, ra_data=data)


def test_x64_error_bytes(tmp_path: Path) -> None:
    '''X64 images followed by error bytes MUST report the sectors with errors.'''
    path = tmp_path / 'disk.x64'
    path.write_bytes(_x64(errors=1) + bytes(cbm_disk(cbm8bit.D64_35)) + b'\x02' * 3 + b'\x01' * 680)
    assert CBMX64.file_match(path) == FormatMatch.FULL_MATCH
    assert CBMX64(path).info['error_sectors'] == 3


@pytest.mark.parametrize('header, size, expected', (
    (_x64(device=0x40), None, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_x64(device=0x11), None, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_x64(tracks=41), None, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_x64(device=0x08, tracks=80), None, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_x64(), 174848 + 64 + 1, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'C\x15AD' + _x64()[4:], None, FormatMatch.BAD_STRUCTURE),
    (_x64(), 1000, FormatMatch.INVALID),
))
def test_x64_rejected(header: bytes, size: int | None, expected: FormatMatch, tmp_path: Path) -> None:
    '''X64 images with unknown drive types or sizes not matching their layout MUST NOT match fully.'''
    data = header + bytes(cbm_disk(cbm8bit.D64_35))
    if size is not None:
        data = data.ljust(size, b'\0')[:size]
    path = tmp_path / 'disk.x64'
    path.write_bytes(data)
    assert CBMX64.file_match(path) == expected


def test_x64_unknown_layout_on_load(tmp_path: Path) -> None:
    '''Loading an X64 image whose layout cannot be determined MUST fail.'''
    path = tmp_path / 'disk.x64'
    path.write_bytes(_x64(device=0x40) + bytes(cbm_disk(cbm8bit.D64_35)))
    with pytest.raises(ValueError, match='not a valid size'):
        CBMX64(path)


@pytest.mark.parametrize('geometry, errors', (('D64_35', False), ('D64_40', True), ('D64_42', False)))
def test_convert_d64_x64_round_trip(geometry: str, errors: bool, tmp_path: Path) -> None:
    '''D64 images MUST convert to X64 images for a 1541 drive that convert back unchanged.'''
    layout = getattr(cbm8bit, geometry)
    data = bytes(cbm_disk(layout, _FILES)) + (b'\x01' * layout.sectors if errors else b'')
    source = tmp_path / 'disk.d64'
    source.write_bytes(data)
    target = tmp_path / 'disk.x64'

    CBMX64.convert(CBMD64(source), target)
    assert target.read_bytes() == _x64(tracks=len(layout.tracks), errors=int(errors), description=b'') + data
    rom = CBMX64(target)
    assert rom.headers['X64 Header']['Device Type'].value == '1541'
    assert rom.has_error_bytes is errors

    back = tmp_path / 'back.d64'
    CBMD64.convert(rom, back)
    assert back.read_bytes() == data


def test_convert_x64_to_d64_rejects_other_drives(tmp_path: Path) -> None:
    '''X64 images of disks other than 1541 disks MUST NOT convert to D64 images.'''
    source = tmp_path / 'disk.x64'
    source.write_bytes(_x64(device=0x08, tracks=80) + bytes(cbm_disk(cbm8bit.D81)))
    target = tmp_path / 'disk.d64'
    with pytest.raises(ValueError, match='1581 disk rather than a 1541'):
        CBMD64.convert(CBMX64(source), target)
    assert not target.exists()


@pytest.mark.parametrize('function', ('_convert_to_x64', '_strip_x64'))
def test_convert_requires_disk_source(function: str, tmp_path: Path) -> None:
    '''Disk conversions MUST reject sources that are not Commodore DOS disk images.'''
    source = tmp_path / 'game.prg'
    source.write_bytes(b'\x01\x08' + bytes(8))
    with pytest.raises(ValueError, match='not a Commodore DOS disk image'):
        convert = getattr(cbm8bit, function)
        if function == '_strip_x64':
            convert = partial(convert, geometries=(cbm8bit.D64_35,))
        convert(CBMProgram(source), tmp_path / 'out')


def test_x64_filesystem_access(tmp_path: Path) -> None:
    '''Files of X64 images MUST be read from the sector data after the header.'''
    data = _x64() + bytes(cbm_disk(cbm8bit.D64_35, _FILES))
    path = tmp_path / 'disk.x64'
    path.write_bytes(data)
    rom = CBMX64(path)
    _, node = resolve_path(rom, 'fs0/GAME.prg')
    assert isinstance(node, ROMFSFile)
    assert node.seek(254) == 254
    assert node.read(4) == _PROGRAM[254:258]
    assert rom['raw'].read() == data


def test_x64_without_filesystem(tmp_path: Path) -> None:
    '''X64 images without a usable directory MUST still load without a filesystem.'''
    image = cbm_disk(cbm8bit.D64_35)
    header = cbm8bit.D64_35.offset(18, 0)
    image[header + 0xa5:header + 0xa7] = b'\0\0'
    path = tmp_path / 'disk.x64'
    path.write_bytes(_x64() + bytes(image))
    rom = CBMX64(path)
    assert rom.filesystem is None
    assert 'fs0' not in rom



@pytest.mark.parametrize('errors', (False, True))
def test_d71_valid(errors: bool, tmp_path: Path) -> None:
    '''D71 images, with or without error bytes, MUST match and report their header.'''
    data = bytes(cbm_disk(cbm8bit.D71, _FILES)) + (b'\x01' * cbm8bit.D71.sectors if errors else b'')
    path = tmp_path / 'disk.d71'
    path.write_bytes(data)

    assert CBMD71.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMD71, FormatMatch.HEURISTIC_MATCH)
    rom = CBMD71(path)
    assert rom.info['tracks'] == 70
    assert rom.has_error_bytes is errors
    assert rom.info['disk_name'] == 'TEST DISK'
    assert rom.info['dos_type'] == '2A'
    assert rom.info['filesystem'] == 'CBM DOS (1571)'
    assert _files(rom) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}
    check_ids(rom, data, ra_data=data)


def test_d71_second_side_file(tmp_path: Path) -> None:
    '''Files on the second side of D71 images MUST be read from tracks 36 to 70.'''
    big = bytes(range(256)) * 400
    path = tmp_path / 'disk.d71'
    path.write_bytes(cbm_disk(cbm8bit.D71, (DiskFile(b'BIG', big),), reserved=range(1, 36)))
    rom = CBMD71(path)
    assert _files(rom) == {'BIG.prg': big}
    _, node = resolve_path(rom, 'fs0/BIG.prg')
    assert isinstance(node, ROMFSFile)
    assert node.seek(-3, 2) == len(big) - 3
    assert node.read() == big[-3:]


@pytest.mark.parametrize('size, expected', ((349696, FormatMatch.EXTENSION_MATCH), (349696 + 256, FormatMatch.INVALID)))
def test_d71_rejected(size: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''D71 images without a CBM DOS header or of other sizes MUST NOT match heuristically.'''
    path = tmp_path / 'disk.d71'
    path.write_bytes(bytes(size))
    assert CBMD71.file_match(path) == expected



def test_convert_x64_to_d71(tmp_path: Path) -> None:
    '''X64 images of double-sided 1571 disks MUST convert to D71 images, and others MUST NOT.'''
    data = bytes(cbm_disk(cbm8bit.D71, _FILES))
    source = tmp_path / 'disk.x64'
    source.write_bytes(_x64(device=0x05, tracks=35, sides=1) + data)
    target = tmp_path / 'disk.d71'
    CBMD71.convert(CBMX64(source), target)
    assert target.read_bytes() == data

    other = tmp_path / 'other.x64'
    other.write_bytes(_x64() + bytes(cbm_disk(cbm8bit.D64_35)))
    with pytest.raises(ValueError, match='1541 disk rather than a 1571'):
        CBMD71.convert(CBMX64(other), tmp_path / 'other.d71')



@pytest.mark.parametrize('geometry, errors', (('D81', False), ('D81', True), ('D81_81', False), ('D81_83', True)))
def test_d81_valid(geometry: str, errors: bool, tmp_path: Path) -> None:
    '''D81 images of 80 to 83 tracks, with or without error bytes, MUST match and report their header.'''
    layout = getattr(cbm8bit, geometry)
    data = bytes(cbm_disk(layout, _FILES)) + (b'\x01' * layout.sectors if errors else b'')
    path = tmp_path / 'disk.d81'
    path.write_bytes(data)

    assert CBMD81.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMD81, FormatMatch.HEURISTIC_MATCH)
    rom = CBMD81(path)
    assert rom.info['tracks'] == len(layout.tracks)
    assert rom.has_error_bytes is errors
    assert rom.info['disk_name'] == 'TEST DISK'
    assert rom.info['dos_type'] == '3D'
    assert rom.info['filesystem'] == 'CBM DOS (1581)'
    assert _files(rom) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}
    check_ids(rom, data, ra_data=data)


def test_d81_partition(tmp_path: Path) -> None:
    '''1581 partitions MUST expose the whole tracks they span.'''
    image = cbm_disk(cbm8bit.D81, (DiskFile(b'PART', b'', kind=0x85),))
    entry = cbm8bit.D81.offset(40, 3)
    image[entry + 3:entry + 5] = b'\x0a\x00'
    image[entry + 0x1e:entry + 0x20] = (120).to_bytes(2, 'little')
    start = cbm8bit.D81.offset(10, 0)
    image[start:start + 120 * 256] = bytes(range(256)) * 120
    path = tmp_path / 'disk.d81'
    path.write_bytes(image)
    assert _files(CBMD81(path)) == {'PART.cbm': bytes(range(256)) * 120}


@pytest.mark.parametrize('size, expected', ((819200, FormatMatch.EXTENSION_MATCH), (819200 + 256, FormatMatch.INVALID)))
def test_d81_rejected(size: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''D81 images without a CBM DOS header or of other sizes MUST NOT match heuristically.'''
    path = tmp_path / 'disk.d81'
    path.write_bytes(bytes(size))
    assert CBMD81.file_match(path) == expected



def test_convert_x64_to_d81(tmp_path: Path) -> None:
    '''X64 images of 1581 disks MUST convert to D81 images, and others MUST NOT.'''
    data = bytes(cbm_disk(cbm8bit.D81, _FILES))
    source = tmp_path / 'disk.x64'
    source.write_bytes(_x64(device=0x08, tracks=80) + data)
    target = tmp_path / 'disk.d81'
    CBMD81.convert(CBMX64(source), target)
    assert target.read_bytes() == data

    other = tmp_path / 'other.x64'
    other.write_bytes(_x64() + bytes(cbm_disk(cbm8bit.D64_35)))
    with pytest.raises(ValueError, match='1541 disk rather than a 1581'):
        CBMD81.convert(CBMX64(other), tmp_path / 'other.d81')



def test_d80_valid(tmp_path: Path) -> None:
    '''D80 images MUST match and report their header.'''
    data = bytes(cbm_disk(cbm8bit.D80, _FILES, reserved=(38,)))
    path = tmp_path / 'disk.d80'
    path.write_bytes(data)

    assert CBMD80.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMD80, FormatMatch.HEURISTIC_MATCH)
    rom = CBMD80(path)
    assert rom.info['tracks'] == 77
    assert rom.has_error_bytes is False
    assert rom.info['disk_name'] == 'TEST DISK'
    assert rom.info['dos_type'] == '2C'
    assert rom.info['filesystem'] == 'CBM DOS (8050)'
    assert _files(rom) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}
    check_ids(rom, data, ra_data=data)


@pytest.mark.parametrize('size, expected', ((533248, FormatMatch.EXTENSION_MATCH), (533248 + 2083, FormatMatch.INVALID)))
def test_d80_rejected(size: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''D80 images without a CBM DOS header or of other sizes MUST NOT match heuristically.'''
    path = tmp_path / 'disk.d80'
    path.write_bytes(bytes(size))
    assert CBMD80.file_match(path) == expected



def test_convert_x64_to_d80(tmp_path: Path) -> None:
    '''X64 images of 8050 disks MUST convert to D80 images, and others MUST NOT.'''
    data = bytes(cbm_disk(cbm8bit.D80, _FILES, reserved=(38,)))
    source = tmp_path / 'disk.x64'
    source.write_bytes(_x64(device=0x20, tracks=77) + data)
    target = tmp_path / 'disk.d80'
    CBMD80.convert(CBMX64(source), target)
    assert target.read_bytes() == data

    other = tmp_path / 'other.x64'
    other.write_bytes(_x64() + bytes(cbm_disk(cbm8bit.D64_35)))
    with pytest.raises(ValueError, match='1541 disk rather than a 8050'):
        CBMD80.convert(CBMX64(other), tmp_path / 'other.d80')



def test_d82_valid(tmp_path: Path) -> None:
    '''D82 images MUST match and report their header.'''
    data = bytes(cbm_disk(cbm8bit.D82, _FILES, reserved=(38,)))
    path = tmp_path / 'disk.d82'
    path.write_bytes(data)

    assert CBMD82.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMD82, FormatMatch.HEURISTIC_MATCH)
    rom = CBMD82(path)
    assert rom.info['tracks'] == 154
    assert rom.info['disk_name'] == 'TEST DISK'
    assert rom.info['dos_type'] == '2C'
    assert rom.info['filesystem'] == 'CBM DOS (8250)'
    assert _files(rom) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}
    check_ids(rom, data, ra_data=data)


@pytest.mark.parametrize('size, expected', ((1066496, FormatMatch.EXTENSION_MATCH), (1066496 + 4166, FormatMatch.INVALID)))
def test_d82_rejected(size: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''D82 images without a CBM DOS header or of other sizes MUST NOT match heuristically.'''
    path = tmp_path / 'disk.d82'
    path.write_bytes(bytes(size))
    assert CBMD82.file_match(path) == expected



def test_convert_x64_to_d82(tmp_path: Path) -> None:
    '''X64 images of 8250 and SFD-1001 disks MUST convert to D82 images, and others MUST NOT.'''
    data = bytes(cbm_disk(cbm8bit.D82, _FILES, reserved=(38,)))
    source = tmp_path / 'disk.x64'
    source.write_bytes(_x64(device=0x30, tracks=77, sides=1) + data)
    target = tmp_path / 'disk.d82'
    CBMD82.convert(CBMX64(source), target)
    assert target.read_bytes() == data

    other = tmp_path / 'other.x64'
    other.write_bytes(_x64(device=0x20, tracks=77) + bytes(cbm_disk(cbm8bit.D80, reserved=(38,))))
    with pytest.raises(ValueError, match='8050 disk rather than a 8250'):
        CBMD82.convert(CBMX64(other), tmp_path / 'other.d82')



def _partition_info(rom: CBMD1M | CBMD2M | CBMD4M) -> tuple[Mapping[str, object], ...]:
    '''Return the reported partitions of a CMD FD image.'''
    return cast('tuple[Mapping[str, object], ...]', rom.info['partitions'])


def _fd_partitions(sectors: int) -> tuple[FDPartition, ...]:
    '''Return a native, a 1541, and a 1571 partition holding test files, and a 1581 partition if it fits on the disk.'''
    partitions = (
        FDPartition(kind=1, name=b'NATIVE', start=0, blocks=0x100, data=bytes(cbm_disk(cbm8bit.native(2), _FILES, dos_type=b'1H'))),
        FDPartition(kind=2, name=b'GAMES', start=0x100, blocks=342, data=bytes(cbm_disk(cbm8bit.D64_35, _FILES))),
        FDPartition(kind=3, name=b'DOUBLE', start=0x256, blocks=683, data=bytes(cbm_disk(cbm8bit.D71, _FILES))),
    )
    if sectors == 3240:
        return partitions
    return (*partitions, FDPartition(kind=4, name=b'BIG', start=0x501, blocks=1600, data=bytes(cbm_disk(cbm8bit.D81, _FILES))))


@pytest.mark.parametrize('cls, sectors, errors', (
    ('CBMD1M', 3240, False),
    ('CBMD1M', 3240, True),
    ('CBMD2M', 6480, False),
    ('CBMD4M', 12960, True),
))
def test_cmd_fd_valid(cls: str, sectors: int, errors: bool, tmp_path: Path) -> None:
    '''CMD FD images MUST match heuristically and report their partitions and the disk headers in them.'''
    rom_cls = getattr(cbm8bit, cls)
    data = bytes(cmd_fd(sectors, _fd_partitions(sectors), default=2)) + (b'\x05' * 3 + b'\x01' * (sectors - 3) if errors else b'')
    path = tmp_path / f'disk{next(iter(rom_cls.META.file_extensions))}'
    path.write_bytes(data)

    assert rom_cls.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (rom_cls, FormatMatch.HEURISTIC_MATCH)
    rom = rom_cls(path)
    assert rom.has_error_bytes is errors
    assert rom.info['error_sectors'] == (3 if errors else 0)
    assert rom.info['default_partition'] == 2
    partitions = _partition_info(rom)
    assert [(p['number'], p['name'], p['type'], p['offset'], p['size']) for p in partitions] == [
        (1, 'NATIVE', 'Native', 0, 0x20000),
        (2, 'GAMES', '1541 emulation', 0x20000, 342 * 0x200),
        (3, 'DOUBLE', '1571 emulation', 0x4ac00, 683 * 0x200),
        (4, 'BIG', '1581 emulation', 0xa0200, 1600 * 0x200),
    ][:len(partitions)]
    assert [(p['disk_name'], p['dos_type']) for p in partitions] == [
        ('TEST DISK', '1H'), ('TEST DISK', '2A'), ('TEST DISK', '2A'), ('TEST DISK', '3D'),
    ][:len(partitions)]
    assert len(partitions) == (3 if sectors == 3240 else 4)
    geometries = [cbm8bit.native(2), cbm8bit.D64_35, cbm8bit.D71, cbm8bit.D81]
    assert [p.geometry for p in rom.partitions] == geometries[:len(partitions)]
    assert [p['filesystem'] for p in partitions] == [
        'CBM DOS (CMD native)', 'CBM DOS (1541)', 'CBM DOS (1571)', 'CBM DOS (1581)',
    ][:len(partitions)]
    assert [fs is not None and fs.geometry for fs in rom.filesystems] == geometries[:len(partitions)]
    for index in range(len(partitions)):
        assert _files_of(rom[f'fs{index}']) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}
    assert f'fs{len(partitions)}' not in rom
    assert rom['data'] is rom.filesystems[1]
    check_ids(rom, data, ra_data=data)


def test_cmd_fd_partition_table(tmp_path: Path) -> None:
    '''Unknown, empty, oversized, and unformatted partitions MUST be listed only when they fit before the system partition.'''
    partitions = (
        FDPartition(kind=5, name=b'CPM', start=0, blocks=100),
        FDPartition(kind=9, name=b'ODD', start=100, blocks=1),
        FDPartition(kind=2, name=b'EMPTY', start=101, blocks=0),
        FDPartition(kind=2, name=b'HUGE', start=101, blocks=1500),
        FDPartition(kind=2, name=b'SMALL', start=101, blocks=2),
        FDPartition(kind=1, name=b'TINY', start=103, blocks=1),
        FDPartition(kind=0xff, name=b'SYSTEM', start=0, blocks=1),
    )
    path = tmp_path / 'disk.d1m'
    path.write_bytes(cmd_fd(3240, partitions))
    rom = CBMD1M(path)
    assert [(p['name'], p['type']) for p in _partition_info(rom)] == [
        ('CPM', '1581 CP/M emulation'), ('ODD', 'Unknown (9)'), ('SMALL', '1541 emulation'), ('TINY', 'Native'),
    ]
    assert [p.geometry for p in rom.partitions] == [None, None, None, None]
    assert all('disk_name' not in p for p in _partition_info(rom))
    assert rom.filesystems == (None, None, None, None)
    assert 'fs0' not in rom
    assert not isinstance(rom['data'], CBMDOSImage)


@pytest.mark.parametrize('name, size, expected', (
    ('disk.d1m', 3240 * 256, FormatMatch.EXTENSION_MATCH),
    ('disk.d1m', 3240 * 256 + 1, FormatMatch.INVALID),
    ('disk.d2m', 6480 * 256, FormatMatch.EXTENSION_MATCH),
    ('disk.d4m', 12960 * 257, FormatMatch.EXTENSION_MATCH),
))
def test_cmd_fd_rejected(name: str, size: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''CMD FD images without a system partition or of other sizes MUST NOT match heuristically.'''
    path = tmp_path / name
    path.write_bytes(bytes(size))
    cls = {'.d1m': CBMD1M, '.d2m': CBMD2M, '.d4m': CBMD4M}[path.suffix]
    assert cls.file_match(path) == expected


def test_cmd_fd_without_system_partition(tmp_path: Path) -> None:
    '''CMD FD images without a system partition MUST load without partitions, and of other sizes MUST NOT load.'''
    path = tmp_path / 'disk.d1m'
    path.write_bytes(bytes(3240 * 256))
    rom = CBMD1M(path)
    assert rom.partitions == ()
    assert rom.info['partitions'] == ()
    assert 'default_partition' not in rom.info

    other = tmp_path / 'other.d1m'
    other.write_bytes(bytes(3240 * 256 + 1))
    with pytest.raises(ValueError, match='not a valid size'):
        CBMD1M(other)


def test_cmd_fd_truncated() -> None:
    '''Truncated CMD FD images MUST NOT probe as holding a system partition, and their tables MUST NOT be read.'''
    image = io.BytesIO(bytes(cmd_fd(3240))[:3200 * 256 + 5 * 256 + 0x80])
    assert cbm8bit.probe_cmdfd(image, 3240) is False
    with pytest.raises(ValueError, match='Truncated CMD FD image'):
        cbm8bit.read_table(image, 3240)



def _files_of(fs: object) -> dict[str, bytes]:
    '''Return the contents of the files in the root of a Commodore DOS filesystem part.'''
    assert isinstance(fs, CBMDOSImage)
    return {filename: child.read() for filename, child in fs.children.items() if isinstance(child, ROMFSFile)}


def _record(kind: int, track: int, sector: int, filename: bytes) -> bytes:
    '''Build the 30 bytes of a directory entry after its first two bytes.'''
    record = bytearray(32)
    record[2:5] = bytes((kind, track, sector))
    record[5:0x15] = filename.ljust(16, b'\xa0')
    record[0x1e] = 1
    return bytes(record[2:])


def _native_with_subdirectories() -> bytes:
    '''Build a native partition holding the test files and subdirectories on track 3, including broken ones.'''
    geometry = cbm8bit.native(3)
    image = cbm_disk(geometry, _FILES, dos_type=b'1H')
    root = geometry.offset(1, 0x22)
    for slot, record in enumerate((
        _record(0x86, 3, 0, b'SUB'),
        _record(0x86, 9, 0, b'BROKEN'),
        _record(0x86, 1, 1, b'ROOT'),
        _record(0x86, 3, 5, b'BADCHAIN'),
    ), 3):
        image[root + slot * 0x20 + 2:root + (slot + 1) * 0x20] = record
    sub = geometry.offset(3, 0)
    image[sub:sub + 2] = b'\x03\x01'
    image[sub + 4:sub + 0x14] = b'SUB'.ljust(16, b'\xa0')
    directory = geometry.offset(3, 1)
    image[directory:directory + 2] = b'\x00\xff'
    for slot, record in enumerate((
        _record(0x82, 3, 2, b'INNER'),
        _record(0x86, 3, 0, b'LOOP'),
        _record(0x86, 3, 3, b'DEEP'),
    )):
        image[directory + slot * 0x20 + 2:directory + (slot + 1) * 0x20] = record
    data = geometry.offset(3, 2)
    image[data:data + 8] = b'\x00\x07INSIDE'
    deep = geometry.offset(3, 3)
    image[deep:deep + 2] = b'\x03\x04'
    deep_directory = geometry.offset(3, 4)
    image[deep_directory:deep_directory + 2] = b'\x00\xff'
    bad = geometry.offset(3, 5)
    image[bad:bad + 2] = b'\x09\x00'
    return bytes(image)


def test_cmd_fd_subdirectories(tmp_path: Path) -> None:
    '''Subdirectories of native partitions MUST become directories, leaving out broken and looping ones.'''
    partitions = (
        FDPartition(kind=2, name=b'GAMES', start=0, blocks=342, data=bytes(cbm_disk(cbm8bit.D64_35, _FILES))),
        FDPartition(kind=1, name=b'NATIVE', start=342, blocks=384, data=_native_with_subdirectories()),
    )
    path = tmp_path / 'disk.d1m'
    path.write_bytes(cmd_fd(3240, partitions, default=7))
    rom = CBMD1M(path)
    assert rom['data'] is rom['fs0']

    _, root = resolve_path(rom, 'fs1')
    assert list_entries('fs1', root) == [
        {'name': 'GAME.prg', 'type': 'file'},
        {'name': 'NOTES.seq', 'type': 'file'},
        {'name': 'EMPTY.usr', 'type': 'file'},
        {'name': 'SUB', 'type': 'directory'},
    ]
    _, sub = resolve_path(rom, 'fs1/SUB')
    assert list_entries('SUB', sub) == [
        {'name': 'INNER.prg', 'type': 'file'},
        {'name': 'DEEP', 'type': 'directory'},
    ]
    assert stat_entry('SUB', sub) == {
        'name': 'SUB', 'type': 'directory', 'size': None, 'file_type': 'DIR', 'closed': True, 'locked': False, 'blocks': 1,
    }
    _, deep = resolve_path(rom, 'fs1/SUB/DEEP')
    assert list_entries('DEEP', deep) == []
    _, inner = resolve_path(rom, 'fs1/SUB/INNER.prg')
    assert isinstance(inner, ROMFSFile)
    assert inner.read() == b'INSIDE'
    assert stat_entry('INNER.prg', inner) == {
        'name': 'INNER.prg', 'type': 'file', 'size': 6, 'file_type': 'PRG', 'closed': True, 'locked': False, 'blocks': 1,
    }
    assert rom['raw'].read() == path.read_bytes()


def test_dir_entries_outside_native_partitions(tmp_path: Path) -> None:
    '''Entries of type 6 on disks other than native partitions MUST remain files of an unknown type.'''
    image = cbm_disk(cbm8bit.D64_35, (DiskFile(b'ODD', b'DATA', kind=0x86),))
    path = tmp_path / 'disk.d64'
    path.write_bytes(image)
    assert _files(CBMD64(path)) == {'ODD.6': b'DATA'}



def test_g64_valid(tmp_path: Path) -> None:
    '''G64 images MUST match by their header and report their stored tracks and half-tracks.'''
    data = g64({0: b'\x55' * 100, 1: b'\xaa' * 10, 34: b'\xff' * 7928}, speeds={1: 0x400})
    path = tmp_path / 'disk.g64'
    path.write_bytes(data)

    assert CBMG64.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMG64, FormatMatch.FULL_MATCH)
    alias = tmp_path / 'disk.g41'
    alias.write_bytes(data)
    assert CBMG64.file_match(alias) == FormatMatch.FULL_MATCH
    rom = CBMG64(path)
    header = rom.headers['G64 Header']
    assert header['Version'].value == 0
    assert header['Half-Track Entries'].value == 84
    assert header['Maximum Track Size'].value == 7928
    assert rom.info['stored_tracks'] == 2
    assert rom.info['stored_half_tracks'] == 1
    tracks = rom.gcr_tracks
    assert [(t.side, t.half_track, t.density, t.size) for t in tracks] == [(0, 2, 3, 100), (0, 3, None, 10), (0, 36, 2, 7928)]
    assert path.read_bytes()[tracks[0].offset:tracks[0].offset + 100] == b'\x55' * 100
    check_ids(rom, data, ra_data=data)


@pytest.mark.parametrize('data, message', (
    (g64({}, version=1), None),
    (g64({}, entries=0) + bytes(8), None),
    (g64({}, entries=85), None),
    (g64({}, maximum=7928)[:0x0c + 84 * 8 - 1], 'Truncated G64 track tables'),
    (g64({0: b'\x55' * 8000}, maximum=8000)[:0x0a] + (7928).to_bytes(2, 'little') + g64({0: b'\x55' * 8000}, maximum=8000)[0x0c:], 'more than'),
    (g64({0: b'\x55' * 100})[:0x0c + 84 * 8 + 50], 'runs past the end'),
    (g64({0: b'\x55' * 100})[:0x0c + 84 * 8], 'starts past the end'),
    (g64({0: b'\x55' * 100}, speeds={0: 0x100000}), 'Speed zone data'),
))
def test_g64_rejected(data: bytes, message: str | None, tmp_path: Path) -> None:
    '''G64 images with an unknown version or entry count MUST only partially match, and those with broken track tables MUST NOT load.'''
    path = tmp_path / 'disk.g64'
    path.write_bytes(data)
    assert CBMG64.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    if message is None:
        CBMG64(path)
    else:
        with pytest.raises(ValueError, match=message):
            CBMG64(path)



def test_g64_truncated_header() -> None:
    '''Reading the track tables of a G64 image MUST fail when its header is truncated.'''
    with pytest.raises(ValueError, match='Truncated G64 header'):
        cbm8bit.read_g64(io.BytesIO(b'GCR-1541\x00'), 9)



def _g64_disk(geometry: Geometry, image: bytes, **changes: bytes) -> bytes:
    '''Build a G64 image of a 1541 disk, replacing the GCR data of the tracks named `track<N>` in `changes`.'''
    tracks = gcr_tracks(geometry, image)
    tracks.update((int(name[5:]), data) for name, data in changes.items())
    return g64({(track - 1) * 2: data for track, data in tracks.items()}, maximum=8192)


@pytest.mark.parametrize('geometry', ('D64_35', 'D64_40', 'D64_42'))
def test_g64_filesystem(geometry: str, tmp_path: Path) -> None:
    '''The sectors of G64 images MUST be decoded, and the filesystem on them exposed.'''
    layout = getattr(cbm8bit, geometry)
    image = bytes(cbm_disk(layout, _FILES))
    path = tmp_path / 'disk.g64'
    path.write_bytes(_g64_disk(layout, image))
    rom = CBMG64(path)

    assert rom.geometry == layout
    assert rom.read_disk() == image
    assert rom.info['tracks'] == len(layout.tracks)
    assert rom.info['undecoded_sectors'] == 0
    assert rom.info['disk_name'] == 'TEST DISK'
    assert rom.info['disk_id'] == '01'
    assert rom.info['filesystem'] == 'CBM DOS (1541)'
    assert _files(rom) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}
    assert rom['data'] is rom.filesystem


def test_g64_damaged_sectors(tmp_path: Path) -> None:
    '''Sectors with bad checksums, wrong tracks, or invalid GCR data, and sectors of missing tracks, MUST be left undecoded.'''
    layout = cbm8bit.D64_35
    image = bytes(cbm_disk(layout, _FILES, reserved=(1,)))
    image = bytes(range(0x100)) * 21 + image[21 * 0x100:]
    sector = partial(gcr_sector, 1)
    track1 = b''.join((
        sector(0, image[0:0x100], data_checksum=0x55),
        sector(1, image[0x100:0x200], header_checksum=0x55),
        sector(2, image[0x200:0x300], header_track=2),
        sector(3, image[0x300:0x400])[:20] + bytes(400),
        b'\xff' * 5 + gcr_sector(1, 4, image[0x400:0x500])[5:16] + bytes(400),
        b''.join(sector(index, image[index * 0x100:(index + 1) * 0x100]) for index in range(5, 21)),
        sector(5, b'\x01' * 0x100),
    ))
    path = tmp_path / 'disk.g64'
    path.write_bytes(_g64_disk(layout, image, track1=track1, track35=b''))
    rom = CBMG64(path)

    assert rom.info['undecoded_sectors'] == 5 + 17
    decoded = rom.read_disk()
    assert decoded[0:0x500] == bytes(0x500)
    assert decoded[0x500:0x1500] == image[0x500:0x1500]
    assert decoded[layout.offset(35, 0):] == bytes(17 * 0x100)
    assert _files(rom) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}


def test_g64_unaligned_and_wrapped_tracks(tmp_path: Path) -> None:
    '''Sectors MUST be decoded from tracks whose sync marks are not byte aligned and whose blocks wrap around their end.'''
    layout = cbm8bit.D64_35
    image = bytes(cbm_disk(layout, _FILES))
    tracks = gcr_tracks(layout, image)
    rotated = {f'track{track}': rotate_bits(data, len(data) * 8 - 300 * 8 - 3) for track, data in tracks.items()}
    path = tmp_path / 'disk.g64'
    path.write_bytes(_g64_disk(layout, image, **rotated))
    rom = CBMG64(path)
    assert rom.info['undecoded_sectors'] == 0
    assert rom.read_disk() == image


def test_g64_half_tracks_ignored(tmp_path: Path) -> None:
    '''Stored half-tracks MUST NOT be decoded as tracks.'''
    layout = cbm8bit.D64_35
    image = bytes(cbm_disk(layout, _FILES))
    tracks = gcr_tracks(layout, image)
    entries = {(track - 1) * 2: data for track, data in tracks.items()}
    entries[1] = gcr_sector(1, 0, b'\x99' * 0x100)
    path = tmp_path / 'disk.g64'
    path.write_bytes(g64(entries, maximum=8192))
    rom = CBMG64(path)
    assert rom.info['stored_half_tracks'] == 1
    assert rom.read_disk() == image


def test_g64_without_filesystem(tmp_path: Path) -> None:
    '''G64 images without decodable sectors MUST load without a filesystem.'''
    path = tmp_path / 'disk.g64'
    path.write_bytes(g64({0: b'\x55' * 100}))
    rom = CBMG64(path)
    assert rom.info['undecoded_sectors'] == 683
    assert 'disk_name' not in rom.info
    assert 'filesystem' not in rom.info
    assert rom.filesystem is None
    assert 'fs0' not in rom


def test_g64_filesystem_access(tmp_path: Path) -> None:
    '''Files in G64 images MUST be reachable through the virtual root, with the raw image left intact.'''
    layout = cbm8bit.D64_35
    data = _g64_disk(layout, bytes(cbm_disk(layout, _FILES)))
    path = tmp_path / 'disk.g64'
    path.write_bytes(data)
    rom = CBMG64(path)

    _, root = resolve_path(rom, 'fs0')
    assert [entry['name'] for entry in list_entries('fs0', root)] == ['GAME.prg', 'NOTES.seq', 'EMPTY.usr']
    _, node = resolve_path(rom, 'fs0/GAME.prg')
    assert isinstance(node, ROMFSFile)
    assert node.seek(300) == 300
    assert node.read(4) == _PROGRAM[300:304]
    assert stat_entry('GAME.prg', node)['size'] == len(_PROGRAM)
    assert rom['raw'].read() == data



def test_gcr_linear_tracks() -> None:
    '''Blocks wrapping around the end of a track MUST only be decoded from circular tracks.'''
    data = gcr_sector(1, 0, bytes(range(0x100)))
    wrapped = rotate_bits(data, len(data) * 8 - 100 * 8)
    assert cbm8bit.decode_track(wrapped, 1, circular=True) == {0: bytes(range(0x100))}
    assert cbm8bit.decode_track(wrapped, 1, circular=False) == {}
    assert cbm8bit.decode_track(data, 1, circular=False) == {0: bytes(range(0x100))}



def _g71_disk(image: bytes) -> bytes:
    '''Build a G71 image of a 1571 disk, storing the tracks of the second side from half-track entry 84.'''
    layout = cbm8bit.D71
    tracks = gcr_tracks(layout, image)
    entries = {(track - 1) * 2 if track <= 35 else 84 + (track - 36) * 2: data for track, data in tracks.items()}
    return g64(entries, magic=b'GCR-1571', entries=168, maximum=8192)


def test_g71_valid(tmp_path: Path) -> None:
    '''G71 images MUST match by their header, and their sectors MUST be decoded into a 1571 disk.'''
    image = bytes(cbm_disk(cbm8bit.D71, _FILES))
    data = _g71_disk(image)
    path = tmp_path / 'disk.g71'
    path.write_bytes(data)

    assert CBMG71.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMG71, FormatMatch.FULL_MATCH)
    rom = CBMG71(path)
    assert rom.headers['G71 Header']['Half-Track Entries'].value == 168
    assert rom.info['stored_tracks'] == 70
    assert rom.geometry == cbm8bit.D71
    assert rom.read_disk() == image
    assert rom.info['undecoded_sectors'] == 0
    assert rom.info['disk_name'] == 'TEST DISK'
    assert rom.info['filesystem'] == 'CBM DOS (1571)'
    assert _files(rom) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}
    _, node = resolve_path(rom, 'fs0/NOTES.seq')
    assert isinstance(node, ROMFSFile)
    assert stat_entry('NOTES.seq', node)['file_type'] == 'SEQ'
    assert node.seek(0) == 0
    assert node.read() == b'HELLO'
    check_ids(rom, data, ra_data=data)


def test_g71_second_side_limits(tmp_path: Path) -> None:
    '''Tracks of the second side past track 35 MUST NOT be decoded, and G71 images MUST hold at most 168 entries.'''
    image = bytes(cbm_disk(cbm8bit.D71, _FILES))
    tracks = gcr_tracks(cbm8bit.D71, image)
    entries = {(track - 1) * 2 if track <= 35 else 84 + (track - 36) * 2: data for track, data in tracks.items()}
    entries[84 + 35 * 2] = gcr_sector(36, 0, b'\x99' * 0x100)
    path = tmp_path / 'disk.g71'
    path.write_bytes(g64(entries, magic=b'GCR-1571', entries=168, maximum=8192))
    assert CBMG71(path).read_disk() == image

    other = tmp_path / 'other.g71'
    other.write_bytes(g64({}, magic=b'GCR-1571', entries=169))
    assert CBMG71.file_match(other) == FormatMatch.PARTIAL_STRUCTURE_MATCH



def _nib_disk(image: bytes) -> bytes:
    '''Build a NIB image capturing every whole track of a 35 track 1541 disk at its standard density.'''
    tracks = gcr_tracks(cbm8bit.D64_35, image)
    density = {track: 3 if track < 18 else 2 if track < 25 else 1 if track < 31 else 0 for track in tracks}
    return nib(tuple((track * 2, density[track] | 0x80, data) for track, data in tracks.items()))


def test_nib_valid(tmp_path: Path) -> None:
    '''NIB images MUST match by their header, report their captured half-tracks, and have their sectors decoded.'''
    image = bytes(cbm_disk(cbm8bit.D64_35, _FILES))
    data = _nib_disk(image)
    path = tmp_path / 'disk.nib'
    path.write_bytes(data)

    assert CBMNIB.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMNIB, FormatMatch.FULL_MATCH)
    rom = CBMNIB(path)
    header = rom.headers['NIB Header']
    assert header['Version'].value == 3
    assert header['Half-Tracks Read'].value is False
    assert rom.info['stored_tracks'] == 35
    assert rom.info['stored_half_tracks'] == 0
    assert [(t.half_track, t.density) for t in rom.gcr_tracks][16:19] == [(34, 3), (36, 2), (38, 2)]
    assert rom.read_disk() == image
    assert rom.info['undecoded_sectors'] == 0
    assert rom.info['disk_name'] == 'TEST DISK'
    assert rom.info['filesystem'] == 'CBM DOS (1541)'
    assert _files(rom) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}
    _, root = resolve_path(rom, 'fs0')
    assert [entry['name'] for entry in list_entries('fs0', root)] == ['GAME.prg', 'NOTES.seq', 'EMPTY.usr']
    check_ids(rom, data, ra_data=data)


def test_nib_half_tracks(tmp_path: Path) -> None:
    '''Captured half-tracks MUST be reported but not decoded.'''
    image = bytes(cbm_disk(cbm8bit.D64_35, _FILES))
    tracks = gcr_tracks(cbm8bit.D64_35, image)
    entries = [(track * 2, 0, data) for track, data in tracks.items()]
    entries.insert(1, (3, 0, gcr_sector(1, 0, b'\x99' * 0x100) * 20))
    path = tmp_path / 'disk.nib'
    path.write_bytes(nib(entries, half_tracks=True))
    rom = CBMNIB(path)
    assert rom.headers['NIB Header']['Half-Tracks Read'].value is True
    assert rom.info['stored_half_tracks'] == 1
    assert rom.read_disk() == image


@pytest.mark.parametrize('data, message', (
    (nib(((1, 0, b'\x55' * 100),)), 'Half-track 1 is not on a 1541 disk'),
    (nib(((86, 0, b'\x55' * 100),)), 'Half-track 86 is not on a 1541 disk'),
    (nib(((2, 0, b'\x55' * 100),)) + b'\x00', 'should be 8448 bytes, not 8449'),
    (nib(((2, 0, b'\x55' * 100),))[:-1], 'should be 8448 bytes, not 8447'),
))
def test_nib_rejected(data: bytes, message: str, tmp_path: Path) -> None:
    '''NIB images with invalid half-tracks or captures that do not match the header MUST only partially match and MUST NOT load.'''
    path = tmp_path / 'disk.nib'
    path.write_bytes(data)
    assert CBMNIB.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    with pytest.raises(ValueError, match=message):
        CBMNIB(path)


def test_nib_full_track_table(tmp_path: Path) -> None:
    '''NIB images MUST list at most 120 captured half-tracks, which fill the track table of the header.'''
    entries = tuple((2 + index % 84, 0, b'\x55' * 100) for index in range(120))
    path = tmp_path / 'disk.nib'
    path.write_bytes(nib(entries))
    assert len(CBMNIB(path).gcr_tracks) == 120



def test_lz77_decompress() -> None:
    '''LZ77 streams MUST decode literals, escaped markers, and copies that overlap their own output.'''
    stream = b'\xab' + b'ABC' + b'\xab\x00' + b'\xab\x04\x03' + b'\xab\x81\x00\x01'
    expected = b'ABC\xabBC\xabB' + b'B' * 128
    assert cbm8bit.decompress(stream) == expected
    assert cbm8bit.decompress(stream, 6) == expected[:8]
    assert cbm8bit.decompress(b'\xab') == b''


@pytest.mark.parametrize('stream, message', (
    (b'', 'Empty LZ77 stream'),
    (b'\xabA\xab', 'Truncated LZ77 stream'),
    (b'\xabA\xab\x84', 'Truncated LZ77 stream'),
    (b'\xabA\xab\x04', 'Truncated LZ77 stream'),
    (b'\xabA\xab\x04\x00', 'starts before'),
    (b'\xabA\xab\x04\x02', 'starts before'),
))
def test_lz77_rejected(stream: bytes, message: str) -> None:
    '''Empty and truncated LZ77 streams, and copies from before the start of the output, MUST be rejected.'''
    with pytest.raises(ValueError, match=message):
        cbm8bit.decompress(stream)


@pytest.mark.parametrize('data', (
    b'',
    b'A',
    bytes(range(0x100)) * 3,
    b'\x55' * 5000 + bytes(range(0x100)) + b'\x55' * 5000,
    bytes((i * 37 + (i >> 5)) & 0xff for i in range(20000)),
    b'ABCDxxABCDyy' + bytes(0x80) + b'ABCDE' + bytes(0x4000) + b'ABCDEF' + bytes(0x10) + b'ABCDEFGHIJ',
))
def test_lz77_round_trip(data: bytes) -> None:
    '''Compressed data MUST start with its least common byte as the marker and decompress to the original data.'''
    stream = cbm8bit.compress(data)
    if not data:
        assert stream == b''
        return
    counts = [data.count(byte) for byte in range(0x100)]
    assert stream[0] == counts.index(min(counts))
    assert cbm8bit.decompress(stream) == data


def test_lz77_compresses_runs() -> None:
    '''Repeated data MUST be coded as copies.'''
    assert len(cbm8bit.compress(b'\x55' * 10000)) < 10


def test_nbz_valid(tmp_path: Path) -> None:
    '''NBZ images MUST match heuristically when they decompress to a NIB header, and have their sectors decoded.'''
    image = bytes(cbm_disk(cbm8bit.D64_35, _FILES))
    nib_data = _nib_disk(image)
    data = cbm8bit.compress(nib_data)
    path = tmp_path / 'disk.nbz'
    path.write_bytes(data)

    assert CBMNBZ.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMNBZ, FormatMatch.HEURISTIC_MATCH)
    rom = CBMNBZ(path)
    assert rom.read_nib() == nib_data
    assert rom.info['decompressed_size'] == len(nib_data)
    assert rom.info['stored_tracks'] == 35
    assert rom.read_disk() == image
    assert rom.info['undecoded_sectors'] == 0
    assert rom.info['disk_name'] == 'TEST DISK'
    assert rom.info['filesystem'] == 'CBM DOS (1541)'
    assert _files(rom) == {'GAME.prg': _PROGRAM, 'NOTES.seq': b'HELLO', 'EMPTY.usr': b''}
    _, node = resolve_path(rom, 'fs0/GAME.prg')
    assert isinstance(node, ROMFSFile)
    assert node.seek(-4, 2) == len(_PROGRAM) - 4
    assert node.read() == _PROGRAM[-4:]
    assert rom['raw'].read() == data
    check_ids(rom, data, ra_data=data)


@pytest.mark.parametrize('data, message', (
    (b'\x00' + bytes(range(1, 0x100)) * 2, 'does not decompress to a NIB image'),
    (b'\xab\xab', 'Truncated LZ77 stream'),
    (b'\x00MNIB-1541-RAW', 'Truncated NIB header'),
    (b'\x00MNIB-1541-RAW' + bytes(range(1, 0x100)), 'Half-track 86 is not'),
))
def test_nbz_rejected(data: bytes, message: str, tmp_path: Path) -> None:
    '''NBZ images that do not decompress to a valid NIB image MUST NOT match heuristically or load.'''
    path = tmp_path / 'disk.nbz'
    path.write_bytes(data)
    expected = FormatMatch.HEURISTIC_MATCH if b'MNIB' in data else FormatMatch.EXTENSION_MATCH
    assert CBMNBZ.file_match(path) == expected
    with pytest.raises(ValueError, match=message):
        CBMNBZ(path)



def test_convert_nib_and_nbz(tmp_path: Path) -> None:
    '''NIB images MUST convert to NBZ images and back without changes, and other images MUST NOT convert.'''
    nib_data = _nib_disk(bytes(cbm_disk(cbm8bit.D64_35, _FILES)))
    source = tmp_path / 'disk.nib'
    source.write_bytes(nib_data)
    compressed = tmp_path / 'disk.nbz'
    CBMNBZ.convert(CBMNIB(source), compressed)
    assert cbm8bit.decompress(compressed.read_bytes()) == nib_data
    assert len(compressed.read_bytes()) < len(nib_data)
    restored = tmp_path / 'restored.nib'
    CBMNIB.convert(CBMNBZ(compressed), restored)
    assert restored.read_bytes() == nib_data

    other = tmp_path / 'disk.d64'
    other.write_bytes(cbm_disk(cbm8bit.D64_35))
    with pytest.raises(ValueError, match='commodore-8bit-d64 is not a NIB image'):
        cbm8bit._convert_nib_to_nbz(CBMD64(other), tmp_path / 'other.nbz')
    with pytest.raises(ValueError, match='commodore-8bit-d64 is not an NBZ image'):
        cbm8bit._convert_nbz_to_nib(CBMD64(other), tmp_path / 'other.nib')



_P64_TRACKS = (
    p64_track(0, 2, 40000, b'\x11' * 50),
    p64_chunk(b'NOTE', b'ignored'),
    p64_track(0, 3, 12, b'\x22' * 3),
    p64_track(1, 36, 39000, b'\x33' * 40),
    p64_track(0, 1, 5, b'\x44'),
    p64_track(0, 86, 5, b'\x44'),
)


def test_p64_valid(tmp_path: Path) -> None:
    '''P64 images MUST match by their header and report their stored half-tracks and flux pulses.'''
    data = p64(_P64_TRACKS, flags=3) + p64_track(0, 4, 1, b'\x55')
    path = tmp_path / 'disk.p64'
    path.write_bytes(data)

    assert CBMP64.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMP64, FormatMatch.FULL_MATCH)
    rom = CBMP64(path)
    header = rom.headers['P64 Header']
    assert header['Version'].value == 0
    assert header['Write Protected'].value is True
    assert header['Sides'].value == 2
    assert [(t.side, t.half_track, t.pulses, t.size) for t in rom.flux_tracks] == [
        (0, 2, 40000, 50), (0, 3, 12, 3), (1, 36, 39000, 40),
    ]
    assert rom.info['stored_tracks'] == 2
    assert rom.info['stored_half_tracks'] == 1
    assert rom.info['flux_pulses'] == 79012
    check_ids(rom, data, ra_data=data)


def test_p64_single_sided(tmp_path: Path) -> None:
    '''P64 images without flags MUST be reported as single sided and not write protected.'''
    path = tmp_path / 'disk.p64'
    path.write_bytes(p64(()))
    rom = CBMP64(path)
    assert rom.headers['P64 Header']['Write Protected'].value is False
    assert rom.headers['P64 Header']['Sides'].value == 1
    assert rom.flux_tracks == ()


def test_p64_without_done(tmp_path: Path) -> None:
    '''P64 chunk streams MUST also end at their end when they lack a `DONE` chunk.'''
    path = tmp_path / 'disk.p64'
    path.write_bytes(p64((p64_track(0, 2, 1, b'\x00'),), done=False))
    assert CBMP64.file_match(path) == FormatMatch.FULL_MATCH
    assert [track.half_track for track in CBMP64(path).flux_tracks] == [2]


@pytest.mark.parametrize('data, message', (
    (p64((), version=1), 'Unknown P64 version 1'),
    (p64((), size=100), 'P64 chunk stream of 100 bytes runs past the end of the image'),
    (p64((), checksum=1), 'P64 chunk stream checksum does not match'),
    (p64((b'HTP\x02',), done=False), r'Truncated P64 chunk header at offset 24'),
    (p64((p64_chunk(b'HTP\x02', b'\x00' * 8)[:-1],), done=False), r"P64 chunk b'HTP\\x02' runs past the end of the chunk stream"),
    (p64((p64_chunk(b'NOTE', b'text', checksum=1),)), r"P64 chunk b'NOTE' checksum does not match"),
    (p64((p64_chunk(b'NOTE', checksum=1),)), r"P64 chunk b'NOTE' checksum does not match"),
    (p64((p64_chunk(b'HTP\x02', b'\x00' * 7),)), 'Truncated P64 chunk of half-track 2 on side 0'),
    (p64((p64_chunk(b'HTP\x82', b'\x00' * 4 + b'\x02\x00\x00\x00\x00'),)), 'Pulse data of half-track 2 on side 1 runs past'),
    (p64((p64_track(0, 2, 1, b''), p64_track(0, 2, 1, b''))), 'Half-track 2 on side 0 is stored more than once'),
))
def test_p64_rejected(data: bytes, message: str, tmp_path: Path) -> None:
    '''P64 images with an unknown version or bad chunks MUST only partially match, and those with bad chunks MUST NOT load.'''
    path = tmp_path / 'disk.p64'
    path.write_bytes(data)
    assert CBMP64.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    if message.startswith('Unknown'):
        return
    with pytest.raises(ValueError, match=message):
        CBMP64(path)


def test_p64_truncated_header(tmp_path: Path) -> None:
    '''Truncated P64 headers MUST NOT match or load.'''
    path = tmp_path / 'disk.p64'
    path.write_bytes(p64(())[:0x17])
    assert CBMP64.file_match(path) == FormatMatch.INVALID
    source = io.BytesIO(p64(())[:0x17])
    with pytest.raises(ValueError, match='Truncated P64 header'):
        cbm8bit.read_p64(source, 0x17)



_TAPE_FILES = (
    TapeFile(b'GAME', _PROGRAM),
    None,
    TapeFile(b'NOTES', b'HELLO', start=0, file_type=0x81),
    TapeFile(b'SNAPSHOT', b'\x01\x02\x03', start=0, end=0, file_type=0),
)


@pytest.mark.parametrize('signature', (b'C64 tape image file', b'C64S tape file', b'C64S tape image file'))
def test_t64_valid(signature: bytes, tmp_path: Path) -> None:
    '''T64 images MUST match by any signature accepted by VICE and report their header and used entries.'''
    data = t64(_TAPE_FILES, signature=signature)
    path = tmp_path / 'tape.t64'
    path.write_bytes(data)

    assert CBMT64.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMT64, FormatMatch.FULL_MATCH)
    rom = CBMT64(path)
    header = rom.headers['T64 Header']
    assert header['Signature'].value == signature.decode()
    assert header['Version'].value == '1.0'
    assert header['Directory Entries'].value == 4
    assert header['Used Entries'].value == 3
    assert header['Description'].value == 'TEST TAPE'
    start = 0x40 + 4 * 0x20
    assert [(e.index, e.entry_type, e.file_type, e.start, e.offset, e.size, e.name) for e in rom.t64_entries] == [
        (0, 1, 0x82, 0x0801, start, len(_PROGRAM), b'GAME'),
        (2, 1, 0x81, 0, start + len(_PROGRAM), 5, b'NOTES'),
        (3, 1, 0, 0, start + len(_PROGRAM) + 5, 0, b'SNAPSHOT'),
    ]
    assert rom.info['files'] == 3
    assert rom.info['unreadable_files'] == 0
    check_ids(rom, data, ra_data=data)


def test_t64_sizes(tmp_path: Path) -> None:
    '''T64 file sizes MUST come from the offsets of the next files and be limited to the end of the image.'''
    files = (
        TapeFile(b'WRONG END', b'\x11' * 10, end=0xc3c6),
        TapeFile(b'SHARED A', b'\x22' * 6),
        TapeFile(b'SHARED B', b'', offset=0x40 + 5 * 0x20 + 10),
        TapeFile(b'LAST', b'\x33' * 8 + b'\x00' * 4, end=0x0801 + 8),
        TapeFile(b'BEYOND', b'', offset=0x10000),
    )
    path = tmp_path / 'tape.t64'
    path.write_bytes(t64(files, entries=5))
    rom = CBMT64(path)
    assert [entry.size for entry in rom.t64_entries] == [10, 6, 6, 8, None]
    assert rom.info['unreadable_files'] == 1

    truncated = tmp_path / 'truncated.t64'
    truncated.write_bytes(t64((TapeFile(b'LONG', b'\x44' * 4, end=0x0801 + 100),)))
    assert [entry.size for entry in CBMT64(truncated).t64_entries] == [4]


def test_t64_no_entries(tmp_path: Path) -> None:
    '''T64 headers listing no directory entries MUST be read as listing one, as in VICE.'''
    data = bytearray(t64((TapeFile(b'GAME', _PROGRAM),)))
    data[0x22:0x24] = bytes(2)
    data[0x24:0x26] = bytes(2)
    path = tmp_path / 'tape.t64'
    path.write_bytes(data)
    assert CBMT64.file_match(path) == FormatMatch.FULL_MATCH
    assert [entry.name for entry in CBMT64(path).t64_entries] == [b'GAME']


@pytest.mark.parametrize('data, message', (
    (t64((TapeFile(b'GAME', b'\x00\x00'),), used=2), 'T64 header lists 2 used entries but only 1 directory entries'),
    (t64((TapeFile(b'GAME', b'\x00\x00'),), entries=3)[:0x40 + 0x40], 'T64 directory of 3 entries runs past the end'),
))
def test_t64_rejected(data: bytes, message: str, tmp_path: Path) -> None:
    '''T64 images listing more used entries than directory entries or a directory past their end MUST only partially match and MUST NOT load.'''
    path = tmp_path / 'tape.t64'
    path.write_bytes(data)
    assert CBMT64.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    with pytest.raises(ValueError, match=message):
        CBMT64(path)


def test_t64_truncated(tmp_path: Path) -> None:
    '''T64 images too short to hold a directory entry MUST NOT match, and truncated headers MUST NOT be read.'''
    path = tmp_path / 'tape.t64'
    path.write_bytes(t64(())[:0x40])
    assert CBMT64.file_match(path) == FormatMatch.INVALID
    with pytest.raises(ValueError, match='Truncated T64 header'):
        cbm8bit.read_t64(io.BytesIO(b'C64S tape file'), 14)


def _tape_files(rom: CBMT64) -> dict[str, bytes]:
    files = {}
    for filename, child in rom.filesystem.children.items():
        assert isinstance(child, ROMFSFile)
        files[filename] = child.read()
    return files


def test_t64_filesystem(tmp_path: Path) -> None:
    '''T64 files MUST be named after their entries and types, with PRG files starting with their start address.'''
    files = (
        TapeFile(b'GAME', _PROGRAM[2:]),
        TapeFile(b'NOTES', b'HELLO', start=0, file_type=0x81),
        TapeFile(b'SNAPSHOT', b'\x01\x02\x03', start=0, end=0, file_type=0),
        TapeFile(b'GAME', b'\x09' * 4, start=0xc000, end=0xc3c6),
        TapeFile(b'A/B', b'', start=0x1000, end=0x1000),
        TapeFile(b'ODD', b'\x07', file_type=0x87),
        TapeFile(b'LOST', b'', offset=0x10000),
    )
    path = tmp_path / 'tape.t64'
    path.write_bytes(t64(files))
    rom = CBMT64(path)
    assert rom['data'] is rom.filesystem
    assert rom['fs0'] is rom.filesystem
    assert rom.filesystem.name == 'TEST TAPE'
    assert rom.filesystem.fs_image is rom.filesystem
    assert rom.info['filesystem'] == 'Commodore T64'
    assert _tape_files(rom) == {
        'GAME.prg': _PROGRAM,
        'NOTES.seq': b'HELLO',
        'SNAPSHOT.frz': b'\x01\x02\x03',
        'GAME.prg~2': b'\x00\xc0' + b'\x09' * 4,
        'A%2FB.prg': b'\x00\x10',
        'ODD.7': b'\x07',
    }
    game = rom.filesystem.children['GAME.prg~2']
    assert game.metadata['file_type'] == 'PRG'
    assert game.metadata['entry_type'] == 1
    assert game.metadata['start_address'] == 0xc000
    assert game.metadata['end_address'] == 0xc004


def test_t64_filesystem_access(tmp_path: Path) -> None:
    '''Files in T64 images MUST be reachable through the virtual root, with the raw image left intact.'''
    data = t64((TapeFile(b'GAME', _PROGRAM[2:]), TapeFile(b'NOTES', b'HELLO', start=0, file_type=0x81)))
    path = tmp_path / 'tape.t64'
    path.write_bytes(data)
    rom = CBMT64(path)

    _, root = resolve_path(rom, 'fs0')
    assert [entry['name'] for entry in list_entries('fs0', root)] == ['GAME.prg', 'NOTES.seq']
    _, node = resolve_path(rom, 'fs0/GAME.prg')
    assert isinstance(node, ROMFSFile)
    assert node.read(4) == _PROGRAM[:4]
    assert node.seek(300) == 300
    assert node.read(4) == _PROGRAM[300:304]
    assert stat_entry('GAME.prg', node)['size'] == len(_PROGRAM)
    assert stat_entry('GAME.prg', node)['start_address'] == 0x0801
    assert rom['raw'].read() == data



_TAP_PULSES = b'\x30' * 100 + b'\x00' + (3000).to_bytes(3, 'little') + b'\x40' * 10


def test_tap_valid(tmp_path: Path) -> None:
    '''TAP images MUST match by their header and report their pulses, clock rate, and duration.'''
    data = tap(_TAP_PULSES)
    path = tmp_path / 'tape.tap'
    path.write_bytes(data)

    assert CBMTAP.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMTAP, FormatMatch.FULL_MATCH)
    rom = CBMTAP(path)
    header = rom.headers['TAP Header']
    assert header['Signature'].value == 'C64-TAPE-RAW'
    assert header['Version'].value == 1
    assert header['Platform'].value == 'C64'
    assert header['Video Standard'].value == 'PAL'
    assert header['Data Size'].value == len(_TAP_PULSES)
    assert rom.clock_rate == 985248
    assert rom.info['data_size'] == len(_TAP_PULSES)
    assert rom.info['pulses'] == 111
    assert rom.info['clock_rate'] == 985248
    assert rom.info['duration'] == round((0x30 * 8 * 100 + 3000 + 0x40 * 8 * 10) / 985248, 3)
    assert 'half_waves' not in rom.info
    check_ids(rom, data, ra_data=data)


@pytest.mark.parametrize('pulses, version, count, cycles', (
    (b'\x10\x00\x20', 0, 3, 0x30 * 8 + 0x800),
    (b'\x10\x00\x01', 1, 1, 0x80),
    (b'\x00\x01\x00\x00\x00\x02\x00\x00\x10', 1, 3, 1 + 2 + 0x80),
))
def test_tap_pulses(pulses: bytes, version: int, count: int, cycles: int) -> None:
    '''Version 0 MUST count 0 bytes as overflow pulses, and later versions MUST read exact lengths, ignoring cut off ones.'''
    assert cbm8bit.pulses(pulses, version) == (count, cycles)


def test_tap_half_waves(tmp_path: Path) -> None:
    '''Version 2 TAP images of C16 tapes MUST report half-waves at the clock rate of the platform.'''
    path = tmp_path / 'tape.tap'
    path.write_bytes(tap(b'\x20' * 1000, version=2, platform=2, video=1, signature=b'C16-TAPE-RAW'))
    rom = CBMTAP(path)
    assert rom.headers['TAP Header']['Signature'].value == 'C16-TAPE-RAW'
    assert rom.headers['TAP Header']['Platform'].value == 'C16 / Plus/4'
    assert rom.headers['TAP Header']['Video Standard'].value == 'NTSC'
    assert rom.info['half_waves'] == 1000
    assert 'pulses' not in rom.info
    assert rom.info['clock_rate'] == 894886
    assert rom.info['duration'] == round(0x20 * 8 * 1000 / 894886, 3)


def test_tap_unknown_clock(tmp_path: Path) -> None:
    '''TAP images of unknown platforms or video standards MUST load without a clock rate or duration.'''
    path = tmp_path / 'tape.tap'
    path.write_bytes(tap(b'\x20' * 10, platform=9, video=7))
    rom = CBMTAP(path)
    assert rom.headers['TAP Header']['Platform'].value == 'Unknown (9)'
    assert rom.headers['TAP Header']['Video Standard'].value == 'Unknown (7)'
    assert rom.clock_rate is None
    assert 'clock_rate' not in rom.info
    assert 'duration' not in rom.info


def test_tap_trailing_data(tmp_path: Path) -> None:
    '''TAP pulse data MUST run to the end of the image even when the header gives a smaller size, as in VICE.'''
    path = tmp_path / 'tape.tap'
    path.write_bytes(tap(b'\x20' * 10, size=4))
    assert CBMTAP.file_match(path) == FormatMatch.FULL_MATCH
    assert CBMTAP(path).info['pulses'] == 10


@pytest.mark.parametrize('data, message', (
    (tap(b'\x20' * 10, version=3), 'Unknown TAP version 3'),
    (tap(b'\x20' * 10, size=11), 'TAP header gives 11 bytes of pulse data but the image holds 10'),
))
def test_tap_rejected(data: bytes, message: str, tmp_path: Path) -> None:
    '''TAP images with an unknown version or cut short of their header size MUST only partially match but still load.'''
    path = tmp_path / 'tape.tap'
    path.write_bytes(data)
    assert CBMTAP.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert CBMTAP(path).info['data_size'] == 10


def test_tap_too_short(tmp_path: Path) -> None:
    '''TAP images holding less than 3 bytes of pulse data MUST NOT match, as in VICE.'''
    path = tmp_path / 'tape.tap'
    path.write_bytes(tap(b'\x20\x20'))
    assert CBMTAP.file_match(path) == FormatMatch.INVALID



_C64_HEADER_BLOCK = b'\x03\x01\x08\x00\x10TEST GAME'.ljust(192, b' ')


def test_csw_valid(tmp_path: Path) -> None:
    '''CSW images holding a block recorded by the C64 ROM tape routines MUST match and report the timing.'''
    data = csw(rom_tape_pulses(_C64_HEADER_BLOCK))
    path = tmp_path / 'tape.csw'
    path.write_bytes(data)

    assert CBMCSW.file_match(path) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0] == (CBMCSW, FormatMatch.FULL_MATCH)
    assert SpectrumCSW.file_match(path) == FormatMatch.NO_MATCH
    rom = CBMCSW(path)
    assert rom.info['rom_tape_timing'] == 'C64 / VIC-20 / PET'
    assert rom.info['version'] == '1.1'
    assert rom.info['sample_rate'] == 44100
    assert rom.info['compression'] == 'RLE'
    check_ids(rom, data, ra_data=data)


@pytest.mark.parametrize('pulses, clock_rate, timing', (
    (rom_tape_pulses(b'\x01', short=300, medium=450, long=600), 1108405, 'C64 / VIC-20 / PET'),
    (rom_tape_pulses(b'\x01', short=400, medium=800, long=1600), 886724, 'C16 / Plus/4'),
))
def test_csw_timings(pulses: list[int], clock_rate: int, timing: str, tmp_path: Path) -> None:
    '''CSW images recorded with the VIC-20 clock rate or the C16 and Plus/4 pulse lengths MUST match.'''
    path = tmp_path / 'tape.csw'
    path.write_bytes(csw(pulses, clock_rate=clock_rate, version=2, compressed=True))
    assert CBMCSW.file_match(path) == FormatMatch.FULL_MATCH
    assert CBMCSW(path).info['rom_tape_timing'] == timing


def test_csw_alignment(tmp_path: Path) -> None:
    '''Pulses MUST be found whichever half-wave they start on, and the second copy countdown MUST be accepted.'''
    path = tmp_path / 'tape.csw'
    path.write_bytes(csw(rom_tape_pulses(b'\x01', countdown=bytes(range(9, 0, -1))), lead=(1000,)))
    assert CBMCSW.file_match(path) == FormatMatch.FULL_MATCH
    assert CBMCSW(path).info['rom_tape_timing'] == 'C64 / VIC-20 / PET'


@pytest.mark.parametrize('pulses', (
    rom_tape_pulses(b'\x01', parity=1),
    rom_tape_pulses(b'\x01', countdown=bytes((0x89, 0x88, 0x87, 0x86, 0x85, 0x84, 0x83, 0x82, 0x82))),
    rom_tape_pulses(b'\x01', countdown=bytes((0x89, 0x88, 0x87, 0x86, 0x05, 0x84, 0x83, 0x82, 0x81))),
    rom_tape_pulses(b'\x01', pilot=31),
    [1000] * 500,
    [384] * 30000,
))
def test_csw_rejected(pulses: list[int], tmp_path: Path) -> None:
    '''CSW images without a valid pilot and countdown MUST NOT match, leaving them to the generic CSW format.'''
    path = tmp_path / 'tape.csw'
    path.write_bytes(csw(pulses))
    assert CBMCSW.file_match(path) == FormatMatch.NO_MATCH
    assert FORMAT_REGISTRY.detect_format(path)[0][0].META.id == 'unknown-csw'
    assert 'rom_tape_timing' not in CBMCSW(path).info
