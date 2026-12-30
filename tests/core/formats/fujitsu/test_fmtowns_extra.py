# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Fujitsu FM Towns optical disc, hard disk, and HxC MFM formats.'''

from typing import TYPE_CHECKING
lazy from struct import pack

import pytest

from frit.core.formats.fujitsu.fmtowns import (
    FMTownsCHD,
    FMTownsCUE,
    FMTownsDisc,
    FMTownsHDD,
    FMTownsHDDHeader,
    FMTownsISO,
    FMTownsISZ,
    FMTownsMFM,
    FMTownsMFMHeader,
    FMTownsTD0,
    FMTownsTD0Header,
)
from frit.core.rom.base import ROMFSFile
from frit.core.rom.magnetic.disk.td0 import td0_crc
from frit.core.types.format import FormatMatch, InvalidFormat
from tests.core.formats.microsoft.helpers import Volume, dir_entry
from tests.upstream_ids import (
    check_bare_image_ids,
    check_ids,
    check_libretro_id,
    libretro_crc,
    retroarch_chd_crc,
    retroarch_cue_crc,
    retroarch_serial,
)
lazy from frit.core.file import open_file
lazy from frit.core.formats.fallback import GenericTD0
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from tests.isz_images import check_isz_libretro_id
lazy from tests.pregap_images import check_chd_pregap, check_cue_pregap

if TYPE_CHECKING:
    from pathlib import Path


def _build_fmtowns_iso(volume_id: bytes = b'TOWNS_TEST') -> bytes:
    # 20 sectors of 2048 bytes: sector 0 has IPL4, sector 16 has ISO 9660 PVD, sector 17 has terminator, sector 18 has root dir.
    disc = bytearray(20 * 2048)
    disc[0:4] = b'IPL4'
    pvd = 16 * 2048
    disc[pvd] = 1
    disc[pvd + 1:pvd + 6] = b'CD001'
    disc[pvd + 6] = 1
    disc[pvd + 40:pvd + 72] = volume_id.ljust(32, b' ')
    disc[pvd + 80:pvd + 88] = pack('<I', 20) + pack('>I', 20)
    disc[pvd + 120:pvd + 124] = pack('<H', 1) + pack('>H', 1)
    disc[pvd + 124:pvd + 128] = pack('<H', 1) + pack('>H', 1)
    disc[pvd + 128:pvd + 132] = pack('<H', 2048) + pack('>H', 2048)
    # Root directory record at PVD + 156 (34 bytes)
    root = pvd + 156
    disc[root] = 34
    disc[root + 2:root + 10] = pack('<I', 18) + pack('>I', 18)
    disc[root + 10:root + 18] = pack('<I', 2048) + pack('>I', 2048)
    disc[root + 25] = 2
    disc[root + 28:root + 32] = pack('<H', 1) + pack('>H', 1)
    disc[root + 32] = 1
    disc[root + 33] = 0
    # Volume descriptor set terminator at sector 17
    term = 17 * 2048
    disc[term] = 255
    disc[term + 1:term + 6] = b'CD001'
    disc[term + 6] = 1
    return bytes(disc)


def test_fmtowns_iso_and_conversion(tmp_path: Path) -> None:
    iso_path = tmp_path / 'towns.iso'
    iso_path.write_bytes(_build_fmtowns_iso())
    assert FORMAT_REGISTRY.detect_format(iso_path) == [(FMTownsISO, FormatMatch.FULL_MATCH)]
    rom = FMTownsISO(iso_path)
    assert rom.info['volume_id'] == 'TOWNS_TEST'

    cue_out = tmp_path / 'out.cue'
    FMTownsCUE.convert(rom, cue_out)
    assert FORMAT_REGISTRY.detect_format(cue_out) == [(FMTownsCUE, FormatMatch.FULL_MATCH)]

    chd_out = tmp_path / 'out.chd'
    FMTownsCHD.convert(rom, chd_out)
    assert FORMAT_REGISTRY.detect_format(chd_out) == [(FMTownsCHD, FormatMatch.FULL_MATCH)]


def test_fmtowns_disc_libretro_id(tmp_path: Path) -> None:
    '''BIN/CUE and CHD images are identified by the CRC32 of the data track, and ISO images only by serial number.'''
    data = _build_fmtowns_iso()
    check_bare_image_ids(FMTownsISO, tmp_path, data)
    rom = FMTownsISO(tmp_path / 'libretro.iso')

    cue = tmp_path / 'out.cue'
    FMTownsCUE.convert(rom, cue)
    assert retroarch_cue_crc(cue) == libretro_crc(data)
    check_libretro_id(FMTownsCUE(cue), libretro_crc(data))

    chd = tmp_path / 'out.chd'
    FMTownsCHD.convert(rom, chd)
    check_libretro_id(FMTownsCHD(chd), retroarch_chd_crc([('MODE1', data)]))

    check_isz_libretro_id(FMTownsISZ, tmp_path, data, serial=None)


def test_fmtowns_disc_libretro_serial(tmp_path: Path) -> None:
    '''RetroArch detects the serial numbers of other systems, which it looks for in all disc images.'''
    data = bytearray(_build_fmtowns_iso())
    data[0x8008:0x8010] = b'PSP GAME'
    data[0x1000:0x100a] = b'ULUS-99999'
    serial = retroarch_serial(bytes(data), 'disc.iso')
    assert serial == 'ULUS-99999'

    iso = tmp_path / 'disc.iso'
    iso.write_bytes(data)
    rom = FMTownsISO(iso)
    check_libretro_id(rom, f'{serial}|serial')
    for fmt, name in ((FMTownsCUE, 'disc.cue'), (FMTownsCHD, 'disc.chd')):
        fmt.convert(rom, tmp_path / name)
        check_libretro_id(fmt(tmp_path / name), f'{serial}|serial')
    check_isz_libretro_id(FMTownsISZ, tmp_path, bytes(data), serial=serial)


def test_fmtowns_disc_pregap(tmp_path: Path) -> None:
    '''The pregap of the data track MUST be included, as RetroArch reads it.'''
    check_cue_pregap(FMTownsCUE, tmp_path, 'MODE1/2048', _build_fmtowns_iso())
    check_chd_pregap(FMTownsCHD, tmp_path, 'MODE1', _build_fmtowns_iso())


def test_fmtowns_hdd_raw_and_hdi(tmp_path: Path) -> None:
    raw = bytearray(0x800)
    raw[0:4] = b'IPL4'
    raw[0x200:0x204] = b'SCSI'
    raw_path = tmp_path / 'disk.h0'
    raw_path.write_bytes(bytes(raw))
    assert FORMAT_REGISTRY.detect_format(raw_path) == [(FMTownsHDD, FormatMatch.FULL_MATCH)]
    for ext in ('.h4', '.h5', '.h6'):
        alias_path = tmp_path / f'disk{ext}'
        alias_path.write_bytes(bytes(raw))
        assert FORMAT_REGISTRY.detect_format(alias_path) == [(FMTownsHDD, FormatMatch.FULL_MATCH)]
    rom_raw = FMTownsHDD(raw_path)
    check_ids(rom_raw, bytes(raw))
    assert rom_raw.headers[FMTownsHDDHeader.META.name]['Headered HDI'].value is False

    hdi = bytearray(0x1000)
    hdi[8:12] = pack('<I', 0x1000)
    hdi_bytes = bytes(hdi) + bytes(raw)
    hdi_path = tmp_path / 'disk.hdi'
    hdi_path.write_bytes(hdi_bytes)
    assert FORMAT_REGISTRY.detect_format(hdi_path) == [(FMTownsHDD, FormatMatch.FULL_MATCH)]
    rom_hdi = FMTownsHDD(hdi_path)
    assert rom_hdi.headers[FMTownsHDDHeader.META.name]['Headered HDI'].value is True


def _encode_mfm_bytes(data: bytes) -> bytes:
    out = bytearray()
    for byte in data:
        hi = ((byte & 0x80) >> 1) | ((byte & 0x40) >> 2) | ((byte & 0x20) >> 3) | ((byte & 0x10) >> 4)
        lo = ((byte & 0x08) << 3) | ((byte & 0x04) << 2) | ((byte & 0x02) << 1) | (byte & 0x01)
        out.append(hi)
        out.append(lo)
    return bytes(out)


def test_fmtowns_mfm(tmp_path: Path) -> None:
    sync = b'\x44\x89\x44\x89\x44\x89'
    track0 = (
        sync + _encode_mfm_bytes(bytes((0xFE, 0, 0, 1, 3, 0, 0)))
        + sync + _encode_mfm_bytes(bytes((0xFB,)) + b'IPL4' + bytes(1020) + b'\x00\x00')
    )
    table_offset = 19
    data_offset = table_offset + 77 * 2 * 11
    table = bytearray()
    for track in range(77):
        for side in range(2):
            size = len(track0) if track == 0 and side == 0 else 0
            table += pack('<HBII', track, side, size, data_offset)
    data = pack('<7sHBHHBI', b'HXCMFM\x00', 77, 2, 360, 500, 0, table_offset) + bytes(table) + track0
    path = tmp_path / 'floppy.mfm'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(FMTownsMFM, FormatMatch.FULL_MATCH)]
    rom = FMTownsMFM(path)
    check_ids(rom, data)
    header = rom.headers[FMTownsMFMHeader.META.name]
    assert header['Tracks'].value == 77
    assert header['Sides'].value == 2
    assert header['RPM'].value == 360


def test_fmtowns_edge_cases(tmp_path: Path) -> None:
    iso_path = tmp_path / 'towns.iso'
    iso_path.write_bytes(_build_fmtowns_iso())
    rom = FMTownsISO(iso_path)
    assert rom.disc_regions == frozendict()
    with open_file(iso_path) as opened:
        assert FMTownsISO.file_match(opened) is FormatMatch.FULL_MATCH
        with pytest.raises(NotImplementedError):
            FMTownsDisc._load(opened)

    # CUE with separate_files
    cue_out = tmp_path / 'out.cue'
    FMTownsCUE.convert(rom, cue_out)
    cue_rom = FMTownsCUE(cue_out)
    assert 'file01' in cue_rom

    # Invalid ISO -> InvalidFormat
    bad_iso = tmp_path / 'bad.iso'
    bad_iso.write_bytes(b'not an iso')
    with pytest.raises(InvalidFormat):
        FMTownsISO(bad_iso)

    # HDI with IPL4 at 0x1000 but missing SCSI at 0x1200
    hdi = bytearray(0x1400)
    hdi[8:12] = pack('<I', 0x1000)
    hdi[0x1000:0x1004] = b'IPL4'
    bad_hdi = tmp_path / 'bad.hdi'
    bad_hdi.write_bytes(bytes(hdi))
    assert FMTownsHDD.file_match(bad_hdi) is FormatMatch.BAD_STRUCTURE

    # MFM with invalid geometry (tracks == 0)
    bad_mfm = tmp_path / 'bad.mfm'
    bad_mfm.write_bytes(pack('<7sHBHHBI', b'HXCMFM\x00', 0, 2, 360, 500, 0, 20) + bytes(64))
    assert FMTownsMFM.file_match(bad_mfm) is FormatMatch.BAD_STRUCTURE


def _fmtowns_td0(boot_sector: bytes, *, sig: bytes = b'TD') -> bytes:
    body = pack('<2sBBBBBBBB', sig, 0, 0, 21, 0, 4, 0, 0, 2)
    out = bytearray(body + pack('<H', td0_crc(body)))
    if sig == b'td':
        out.extend(b'\x01\x02\x03')
        return bytes(out)
    size_code = (len(boot_sector) >> 7).bit_length() - 1
    out.extend(bytes((1, 0, 0, 0)))
    out.extend(bytes((0, 0, 1, size_code, 0, 0)))
    block = b'\x00' + boot_sector
    out.extend(pack('<H', len(block)) + block)
    out.append(0xff)
    return bytes(out)


def test_fmtowns_td0(tmp_path: Path) -> None:
    data = _fmtowns_td0(b'IPL4' + bytes(1020))
    path = tmp_path / 'floppy.td0'
    path.write_bytes(data)
    assert GenericTD0.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(FMTownsTD0, FormatMatch.FULL_MATCH)]
    rom = FMTownsTD0(path)
    check_ids(rom, data)
    header = rom.headers[FMTownsTD0Header.META.name]
    assert header['Version'].value == '2.1'
    assert header['Sides'].value == 2
    assert header['Advanced Compression'].value is False

    renamed = tmp_path / 'floppy.dump'
    renamed.write_bytes(data)
    assert FMTownsTD0.file_match(renamed) is FormatMatch.STRUCTURE_MATCH

    non_towns = tmp_path / 'other.td0'
    non_towns.write_bytes(_fmtowns_td0(bytes(512)))
    assert FMTownsTD0.file_match(non_towns) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(non_towns) == [(GenericTD0, FormatMatch.FULL_MATCH)]

    adv = tmp_path / 'adv.td0'
    adv.write_bytes(_fmtowns_td0(b'', sig=b'td'))
    assert FMTownsTD0.file_match(adv) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(adv) == [(GenericTD0, FormatMatch.FULL_MATCH)]


def test_fmtowns_td0_fat_filesystem(tmp_path: Path) -> None:
    payload = b'FM TOWNS TD0 FAT!'
    volume = Volume(total=1232, per_cluster=1, per_fat=2, root=192, media=0xfe, bpb=False, sector=0x400)
    volume.add_root(0, dir_entry('HELLO', 'TXT', cluster=volume.allocate(payload), size=len(payload)))
    image = bytearray(volume.image)
    image[0:4] = b'IPL4'
    body = pack('<2sBBBBBBBB', b'TD', 0, 0, 21, 0, 4, 0, 0, 2)
    out = bytearray(body + pack('<H', td0_crc(body)))
    for cyl in range(77):
        for side in range(2):
            out.extend(bytes((8, cyl, side, 0)))
            for sec_idx in range(8):
                offset = ((cyl * 2 + side) * 8 + sec_idx) * 0x400
                sec_data = bytes(image[offset:offset + 0x400])
                out.extend(bytes((cyl, side, sec_idx + 1, 3, 0, 0)))
                if any(sec_data):
                    block = b'\x00' + sec_data
                else:
                    block = b'\x01' + pack('<H', 0x200) + b'\x00\x00'
                out.extend(pack('<H', len(block)) + block)
    out.append(0xff)
    path = tmp_path / 'fat.td0'
    path.write_bytes(bytes(out))
    rom = FMTownsTD0(path)
    assert rom.filesystem is not None
    assert rom.info['filesystem'] == 'FAT12'
    assert rom['fs0'] is rom.filesystem
    node = rom.filesystem.children['HELLO.TXT']
    assert isinstance(node, ROMFSFile)
    assert node.read() == payload
