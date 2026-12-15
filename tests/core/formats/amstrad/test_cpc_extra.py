# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Amstrad CPC CDT, SNA, KCR, and VOC formats.'''

from typing import TYPE_CHECKING
lazy import zipfile

lazy from io import BytesIO
lazy from struct import pack

from frit.core.formats.amstrad.cpc import CPCCDT, CPCKCR, CPCSNA, CPCVOC, CPCCDTHeader, CPCKCRHeader, CPCSNAHeader, CPCVOCHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def test_cpc_cdt(tmp_path: Path) -> None:
    data = b'ZXTape!\x1a\x01\x14\x20\x00\x00'
    path = tmp_path / 'tape.cdt'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(CPCCDT, FormatMatch.FULL_MATCH)]
    rom = CPCCDT(path)
    check_ids(rom, data)
    header = rom.headers[CPCCDTHeader.META.name]
    assert header['Major Version'].value == 1
    assert header['Minor Version'].value == 0x14
    assert rom['data'].read() == data


def test_cpc_sna(tmp_path: Path) -> None:
    hdr = bytearray(0x100)
    hdr[0:8] = b'MV - SNA'
    hdr[0x10] = 2
    hdr[0x6b:0x6d] = pack('<H', 64)
    data = bytes(hdr) + bytes(64 * 1024)
    path = tmp_path / 'snap.sna'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(CPCSNA, FormatMatch.FULL_MATCH)]
    rom = CPCSNA(path)
    check_ids(rom, data)
    header = rom.headers[CPCSNAHeader.META.name]
    assert header['Version'].value == 2
    assert header['RAM KiB'].value == 64

    short = tmp_path / 'short.sna'
    short.write_bytes(bytes(hdr))
    assert CPCSNA.file_match(short) == FormatMatch.BAD_STRUCTURE


def test_cpc_kcr(tmp_path: Path) -> None:
    buf = BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('disk.dsk', b'MV - CPC')
        zf.writestr('settings.ini', b'[cpc]\n')
    data = buf.getvalue()
    path = tmp_path / 'game.kcr'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(CPCKCR, FormatMatch.FULL_MATCH)]
    rom = CPCKCR(path)
    check_ids(rom, data)
    header = rom.headers[CPCKCRHeader.META.name]
    assert header['Members'].value == ('disk.dsk', 'settings.ini')


def test_cpc_voc(tmp_path: Path) -> None:
    version = 0x010a
    check = (~version + 0x1234) & 0xffff
    data = pack('<20sHHH', b'Creative Voice File\x1a', 0x1a, version, check) + b'\x00'
    path = tmp_path / 'tape.voc'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(CPCVOC, FormatMatch.FULL_MATCH)]
    rom = CPCVOC(path)
    check_ids(rom, data)
    header = rom.headers[CPCVOCHeader.META.name]
    assert header['Version'].value == (1, 10)
    assert header['Data Offset'].value == 0x1a

    bad = tmp_path / 'bad.voc'
    bad.write_bytes(pack('<20sHHH', b'Creative Voice File\x1a', 0x1a, version, 0))
    assert CPCVOC.file_match(bad) == FormatMatch.BAD_STRUCTURE

    # VOC data offset out of range
    bad_off = tmp_path / 'bad_off.voc'
    bad_off.write_bytes(pack('<20sHHH', b'Creative Voice File\x1a', 0x10, version, check))
    assert CPCVOC.file_match(bad_off) is FormatMatch.BAD_STRUCTURE

    # SNA with version == 0
    bad_sna = bytearray(0x100)
    bad_sna[0:8] = b'MV - SNA'
    p_sna = tmp_path / 'bad_ver.sna'
    p_sna.write_bytes(bytes(bad_sna))
    assert CPCSNA.file_match(p_sna) is FormatMatch.BAD_STRUCTURE

    # KCR with PK\x03\x04 magic but invalid ZIP body
    bad_kcr = tmp_path / 'bad.kcr'
    bad_kcr.write_bytes(b'PK\x03\x04' + b'not a zip' * 4)
    assert CPCKCR.file_match(bad_kcr) is FormatMatch.BAD_STRUCTURE
