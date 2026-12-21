# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for MSX CSW, HxC MFM, and TeleDisk (TD0) formats.'''

from typing import TYPE_CHECKING
lazy import zlib

lazy from struct import pack

import pytest

from frit.core.formats.microsoft.msx import MSXCassetteCSW, MSXDiskMFM, MSXDiskMFMHeader, MSXDiskTD0, MSXDiskTD0Header
from frit.core.rom.base import ROMFSFile
from frit.core.rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFM_HEADER_STRUCT, MFM_TRACK_ENTRY_STRUCT
from frit.core.rom.magnetic.disk.td0 import td0_crc
from frit.core.rom.magnetic.tape.csw import CSW_MAGIC, CSWHeader
from frit.core.types.format import FormatMatch
from tests.core.formats.microsoft.helpers import Volume, dir_entry
from tests.upstream_ids import check_ids
lazy from frit.core.formats.fallback import GenericCSW, GenericMFM, GenericTD0
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def _msx_csw_pulses(blocks: list[bytes], *, rate: int = 48_000, baud: int = 1200) -> bytes:
    short = rate // (baud * 4)
    long = short * 2
    pulses: list[int] = []
    for block in blocks:
        pulses.extend([short] * 300)
        for byte in block:
            # Start bit (0)
            pulses.extend((long, long))
            # 8 data bits LSB-first
            for bit in range(8):
                if (byte >> bit) & 1:
                    pulses.extend((short, short, short, short))
                else:
                    pulses.extend((long, long))
            # 2 stop bits (1, 1)
            pulses.extend((short,) * 8)
        # Silence / gap between blocks
        pulses.append(250)
    return bytes(pulses)


def _csw_v1(payload: bytes, *, rate: int = 48_000) -> bytes:
    return CSW_MAGIC + pack('<BBHBB3x', 1, 1, rate, 1, 0) + payload


def _csw_v2(payload: bytes, *, rate: int = 48_000, compression: int = 2) -> bytes:
    body = zlib.compress(payload) if compression == 2 else payload
    return CSW_MAGIC + pack('<BBIIBBB16s', 2, 0, rate, len(payload), compression, 1, 0, b'frit-test'.ljust(16, b'\0')) + body


@pytest.mark.parametrize(('baud', 'version'), ((1200, 1), (2400, 2)))
def test_msx_csw(tmp_path: Path, baud: int, version: int) -> None:
    header_block = b'\xea' * 10 + b'HELLO '
    data_block = b'PRINT "HI"\x1a' + bytes(245)
    pulses = _msx_csw_pulses([header_block, data_block], baud=baud)
    data = _csw_v1(pulses) if version == 1 else _csw_v2(pulses)
    path = tmp_path / 'tape.csw'
    path.write_bytes(data)
    assert GenericCSW.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(MSXCassetteCSW, FormatMatch.FULL_MATCH)]
    rom = MSXCassetteCSW(path)
    check_ids(rom, data)
    header = rom.headers[CSWHeader.META.name]
    assert header['Sample Rate'].value == 48_000
    assert rom.filesystem is not None
    assert rom.info['baud_rates'] == (baud,)
    assert rom['fs0'] is rom.filesystem
    assert rom['data'] is rom.filesystem
    assert 'cas' in rom
    node = rom.filesystem.children['HELLO']
    assert isinstance(node, ROMFSFile)
    assert node.read().startswith(b'PRINT "HI"')

    renamed = tmp_path / 'tape.dump'
    renamed.write_bytes(data)
    assert MSXCassetteCSW.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


def test_msx_csw_rejects_non_msx_and_invalid(tmp_path: Path) -> None:
    low_rate = tmp_path / 'low.csw'
    low_rate.write_bytes(_csw_v1(bytes((10,)) * 400, rate=8_000))
    assert MSXCassetteCSW.file_match(low_rate) is FormatMatch.NO_MATCH
    assert FORMAT_REGISTRY.detect_format(low_rate) == [(GenericCSW, FormatMatch.FULL_MATCH)]

    non_msx = tmp_path / 'non-msx.csw'
    non_msx.write_bytes(_csw_v1(bytes((25,)) * 64))
    assert MSXCassetteCSW.file_match(non_msx) is FormatMatch.NO_MATCH

    bad_zrle = tmp_path / 'bad-zrle.csw'
    bad_zrle.write_bytes(CSW_MAGIC + pack('<BBIIBBB16s', 2, 0, 48_000, 10, 2, 0, 0, b'') + b'\xff\xff\xff')
    assert MSXCassetteCSW.file_match(bad_zrle) is FormatMatch.BAD_STRUCTURE


def _mfm_encode(data: bytes) -> bytes:
    out = bytearray()
    for byte in data:
        hi = byte >> 4
        lo = byte & 0x0f
        out.append(((hi & 8) << 3) | ((hi & 4) << 2) | ((hi & 2) << 1) | (hi & 1))
        out.append(((lo & 8) << 3) | ((lo & 4) << 2) | ((lo & 2) << 1) | (lo & 1))
    return bytes(out)


def _mfm_track(cyl: int, head: int, sectors: list[tuple[int, bytes]]) -> bytes:
    sync = b'\x44\x89\x44\x89\x44\x89'
    out = bytearray()
    for sec_id, payload in sectors:
        size_code = (len(payload) >> 7).bit_length() - 1
        out.extend(sync)
        out.extend(_mfm_encode(bytes((0xfe, cyl, head, sec_id, size_code, 0, 0))))
        out.extend(sync)
        out.extend(_mfm_encode(bytes((0xfb,)) + payload + b'\x00\x00'))
    return bytes(out)


def _mfm_image(tracks: list[tuple[int, int, bytes]], *, iftype: int = 0x07, sides: int = 1) -> bytes:
    num_tracks = max(t for t, _, _ in tracks) + 1
    table_offset = MFM_HEADER_SIZE
    header = MFM_HEADER_STRUCT.pack(b'HXCMFM\x00', num_tracks, sides, 300, 250, iftype, table_offset)
    data_offset = table_offset + len(tracks) * MFM_TRACK_ENTRY_STRUCT.size
    table = bytearray()
    blobs = bytearray()
    for trk, side, blob in tracks:
        table.extend(MFM_TRACK_ENTRY_STRUCT.pack(trk, side, len(blob), data_offset + len(blobs)))
        blobs.extend(blob)
    return header + bytes(table) + bytes(blobs)


@pytest.mark.parametrize(
    ('iftype', 'boot_prefix'),
    (
        (0x09, bytes(16)),
        (0x07, b'\xeb\xfe\x90MSX-DOS '),
        (0x00, b'\xeb\x3c\x90MSXDOS20'),
    ),
)
def test_msx_mfm(tmp_path: Path, iftype: int, boot_prefix: bytes) -> None:
    boot = boot_prefix.ljust(0x200, b'\0')
    data = _mfm_image([(0, 0, _mfm_track(0, 0, [(1, boot)]))], iftype=iftype)
    path = tmp_path / 'disk.mfm'
    path.write_bytes(data)
    assert GenericMFM.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(MSXDiskMFM, FormatMatch.FULL_MATCH)]
    rom = MSXDiskMFM(path)
    check_ids(rom, data)
    header = rom.headers[MSXDiskMFMHeader.META.name]
    assert header['Tracks'].value == 1
    assert header['Sides'].value == 1

    renamed = tmp_path / 'disk.dump'
    renamed.write_bytes(data)
    assert MSXDiskMFM.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


def test_msx_mfm_rejects_non_msx(tmp_path: Path) -> None:
    data = _mfm_image([(0, 0, _mfm_track(0, 0, [(1, bytes(0x200))]))], iftype=0x07)
    path = tmp_path / 'other.mfm'
    path.write_bytes(data)
    assert MSXDiskMFM.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(path) == [(GenericMFM, FormatMatch.FULL_MATCH)]


def test_msx_mfm_fat_filesystem(tmp_path: Path) -> None:
    payload = b'HELLO MSX MFM!'
    volume = Volume(total=720, per_cluster=2, per_fat=2, root=112, media=0xf8, bpb=True)
    volume.add_root(0, dir_entry('HELLO', 'TXT', cluster=volume.allocate(payload), size=len(payload)))
    image = bytearray(volume.image)
    image[0:11] = b'\xeb\xfe\x90MSX-DOS '
    tracks: list[tuple[int, int, bytes]] = []
    for cyl in range(80):
        secs = [(s + 1, bytes(image[(cyl * 9 + s) * 0x200:(cyl * 9 + s + 1) * 0x200])) for s in range(9)]
        tracks.append((cyl, 0, _mfm_track(cyl, 0, secs)))
    path = tmp_path / 'fat.mfm'
    path.write_bytes(_mfm_image(tracks, iftype=0x09, sides=1))
    rom = MSXDiskMFM(path)
    assert rom.filesystem is not None
    assert rom.info['filesystem'] == 'FAT12'
    assert rom['fs0'] is rom.filesystem
    node = rom.filesystem.children['HELLO.TXT']
    assert isinstance(node, ROMFSFile)
    assert node.read() == payload


def _msx_td0(tracks: list[tuple[int, int, list[tuple[int, bytes]]]], *, sig: bytes = b'TD', sides: int = 1) -> bytes:
    body = pack('<2sBBBBBBBB', sig, 0, 0, 21, 0, 3, 0, 0, sides)
    out = bytearray(body + pack('<H', td0_crc(body)))
    if sig == b'td':
        out.extend(b'\x01\x02\x03')
        return bytes(out)
    for cyl, head, sectors in tracks:
        out.extend(bytes((len(sectors), cyl, head, 0)))
        for sec_id, sec_data in sectors:
            size_code = (len(sec_data) >> 7).bit_length() - 1
            out.extend(bytes((cyl, head, sec_id, size_code, 0, 0)))
            block = b'\x00' + sec_data
            out.extend(pack('<H', len(block)) + block)
    out.append(0xff)
    return bytes(out)


def test_msx_td0(tmp_path: Path) -> None:
    boot = b'\xeb\xfe\x90MSX-DOS '.ljust(0x200, b'\0')
    data = _msx_td0([(0, 0, [(1, boot)])])
    path = tmp_path / 'disk.td0'
    path.write_bytes(data)
    assert GenericTD0.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(MSXDiskTD0, FormatMatch.FULL_MATCH)]
    rom = MSXDiskTD0(path)
    check_ids(rom, data)
    header = rom.headers[MSXDiskTD0Header.META.name]
    assert header['Version'].value == '2.1'
    assert header['Sides'].value == 1

    renamed = tmp_path / 'disk.dump'
    renamed.write_bytes(data)
    assert MSXDiskTD0.file_match(renamed) is FormatMatch.STRUCTURE_MATCH

    other = tmp_path / 'other.td0'
    other.write_bytes(_msx_td0([(0, 0, [(1, bytes(0x200))])]))
    assert MSXDiskTD0.file_match(other) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(other) == [(GenericTD0, FormatMatch.FULL_MATCH)]

    adv = tmp_path / 'adv.td0'
    adv.write_bytes(_msx_td0([], sig=b'td'))
    assert MSXDiskTD0.file_match(adv) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(adv) == [(GenericTD0, FormatMatch.FULL_MATCH)]


def test_msx_td0_fat_filesystem(tmp_path: Path) -> None:
    payload = b'HELLO MSX TD0!'
    volume = Volume(total=720, per_cluster=2, per_fat=2, root=112, media=0xf8, bpb=True)
    volume.add_root(0, dir_entry('HELLO', 'TXT', cluster=volume.allocate(payload), size=len(payload)))
    image = bytearray(volume.image)
    image[0:11] = b'\xeb\xfe\x90MSX-DOS '
    tracks: list[tuple[int, int, list[tuple[int, bytes]]]] = []
    for cyl in range(80):
        secs = [(s + 1, bytes(image[(cyl * 9 + s) * 0x200:(cyl * 9 + s + 1) * 0x200])) for s in range(9)]
        tracks.append((cyl, 0, secs))
    path = tmp_path / 'fat.td0'
    path.write_bytes(_msx_td0(tracks, sides=1))
    rom = MSXDiskTD0(path)
    assert rom.filesystem is not None
    assert rom.info['filesystem'] == 'FAT12'
    assert rom['fs0'] is rom.filesystem
    node = rom.filesystem.children['HELLO.TXT']
    assert isinstance(node, ROMFSFile)
    assert node.read() == payload
