# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for formats shared by the Commodore 8-bit computers.

   Synthetic PRG files follow the VICE file formats specification: a 2-byte
   little-endian load address followed by the program data. Synthetic disk
   images are built by `tests.core.formats.commodore.helpers.cbm_disk`.'''

import io
import struct

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats._platform import Platform
from frit.core.types.format import FormatMatch
from tests.core.formats.commodore.helpers import DiskFile, cbm_disk
from tests.upstream_ids import check_ids
lazy from frit.core.formats.commodore import _cbmdos
lazy from frit.core.formats.commodore.cbm8bit import CBMD64, CBMProgram

if TYPE_CHECKING:
    from pathlib import Path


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


@pytest.mark.parametrize('tracks, errors', ((35, False), (35, True), (40, False), (40, True), (42, False), (42, True)))
def test_d64_valid(tracks: int, errors: bool, tmp_path: Path) -> None:
    '''D64 images of every track count, with or without error bytes, MUST match and report their header.'''
    geometry = {35: _cbmdos.D64_35, 40: _cbmdos.D64_40, 42: _cbmdos.D64_42}[tracks]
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
    assert rom.META.platform == Platform.COMMODORE_8BIT
    check_ids(rom, data, ra_data=data)


def test_d64_long_directory(tmp_path: Path) -> None:
    '''Directories spanning several sectors MUST be followed when probing the disk.'''
    path = tmp_path / 'disk.d64'
    path.write_bytes(cbm_disk(_cbmdos.D64_35, [DiskFile(b'FILE', bytes((n,))) for n in range(20)]))
    assert CBMD64.file_match(path) == FormatMatch.HEURISTIC_MATCH


def test_d64_disk_name_escaped(tmp_path: Path) -> None:
    '''Disk names MUST be escaped like path components, so names of `..` are not used literally.'''
    path = tmp_path / 'disk.d64'
    path.write_bytes(cbm_disk(_cbmdos.D64_35, disk_name=b'..'))
    assert CBMD64(path).info['disk_name'] == '%2E%2E'
    other = tmp_path / 'other.d64'
    other.write_bytes(cbm_disk(_cbmdos.D64_35, disk_name=b'A/B%\x93'))
    assert CBMD64(other).info['disk_name'] == 'A%2FB%25%93'


@pytest.mark.parametrize('change, expected', (
    ((0xa5, b'\x00\x00'), FormatMatch.EXTENSION_MATCH),
    ((0x00, b'\x12\x01'), FormatMatch.EXTENSION_MATCH),
    ((0x00, b'\x30\x00'), FormatMatch.EXTENSION_MATCH),
))
def test_d64_unrecognized_filesystem(change: tuple[int, bytes], expected: FormatMatch, tmp_path: Path) -> None:
    '''D64 images without a DOS type or with a broken directory chain MUST only match by extension and report no header.'''
    image = cbm_disk(_cbmdos.D64_35)
    offset, value = change
    base = _cbmdos.D64_35.offset(18, 0 if offset else 1)
    image[base + offset:base + offset + 2] = value
    path = tmp_path / 'disk.d64'
    path.write_bytes(image)
    assert CBMD64.file_match(path) == expected
    assert 'disk_name' not in CBMD64(path).info


@pytest.mark.parametrize('size, expected', ((174848 + 1, FormatMatch.INVALID), (174848 - 256, FormatMatch.INVALID)))
def test_d64_rejected_sizes(size: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''Files whose size is not one of the D64 layouts MUST NOT match.'''
    path = tmp_path / 'disk.d64'
    path.write_bytes(bytes(cbm_disk(_cbmdos.D64_35)).ljust(size, b'\0')[:size])
    assert CBMD64.file_match(path) == expected


def test_d64_invalid_size_on_load(tmp_path: Path) -> None:
    '''Loading a file whose size is not a D64 layout MUST fail.'''
    path = tmp_path / 'disk.d64'
    path.write_bytes(bytes(cbm_disk(_cbmdos.D64_35)) + bytes(1))
    with pytest.raises(ValueError, match='not a valid size'):
        CBMD64(path)


def test_truncated_sector_data() -> None:
    '''Sector data cut short MUST NOT be probed as a Commodore DOS disk.'''
    data = io.BytesIO(bytes(cbm_disk(_cbmdos.D64_35))[:_cbmdos.D64_35.offset(18, 1)])
    assert not _cbmdos.probe(data, _cbmdos.D64_35)
