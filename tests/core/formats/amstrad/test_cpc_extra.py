# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Amstrad CPC CDT, CSW, SNA, KCR, and VOC formats.'''

from typing import TYPE_CHECKING
lazy import zipfile
lazy import zlib

lazy from binascii import crc_hqx
lazy from io import BytesIO
lazy from struct import pack

import pytest

from frit.core.formats.amstrad.cpc import (
    CPCCDT,
    CPCCSW,
    CPCKCR,
    CPCMFM,
    CPCSNA,
    CPCTD0,
    CPCVOC,
    CPCCDTHeader,
    CPCKCRHeader,
    CPCMFMHeader,
    CPCSNAHeader,
    CPCTD0Header,
    CPCVOCHeader,
)
from frit.core.rom.base import ROMFSFile
from frit.core.rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFM_HEADER_STRUCT, MFM_TRACK_ENTRY_STRUCT
from frit.core.rom.magnetic.disk.td0 import TD0Header, td0_crc
from frit.core.rom.magnetic.tape.csw import CSW_MAGIC, CSWHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.formats.fallback import GenericCSW, GenericMFM, GenericTD0, GenericVOC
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


def _voc_header(*, offset: int = 0x1a, checksum: bool = True) -> bytes:
    version = 0x010a
    check = (~version + 0x1234) & 0xffff if checksum else 0
    return pack('<20sHHH', b'Creative Voice File\x1a', offset, version, check)


def _voc_block(tag: int, data: bytes) -> bytes:
    return bytes((tag,)) + len(data).to_bytes(3, 'little') + data


def _cpc_signal(sync: int, *, valid_crc: bool = True, stereo: bool = False) -> bytes:
    # The firmware sends a one-bit leader, a zero start bit, then bytes MSB first.
    data = bytes(range(256))
    checksum = (crc_hqx(data, 0xffff) ^ 0xffff) ^ (not valid_crc)
    record = bytes((sync,)) + data + checksum.to_bytes(2, 'big') + b'\xff' * 4
    bits = [1] * 2048 + [0] + [(byte >> bit) & 1 for byte in record for bit in range(7, -1, -1)]
    positive = b'\xc0' if not stereo else pack('<hh', 0, 16000)
    negative = b'\x40' if not stereo else pack('<hh', 0, -16000)
    return b''.join((positive * (13 + bit * 13)) + (negative * (13 + bit * 13)) for bit in bits)


@pytest.mark.parametrize(('sync', 'stereo', 'extended'), (
    (0x2c, False, False), (0x16, True, False), (0x16, False, True),
))
def test_cpc_voc(tmp_path: Path, sync: int, stereo: bool, extended: bool) -> None:
    signal = _cpc_signal(sync, stereo=stereo)
    if stereo:
        body = _voc_block(9, pack('<IBBHI', 40000, 16, 2, 4, 0) + signal)
    else:
        # Split mid-wave to verify that continuation blocks preserve timing.
        body = _voc_block(1, bytes((231, 0)) + signal[:1001]) + _voc_block(2, signal[1001:])
    if extended:
        body = _voc_block(8, pack('<HBB', 65536 - 6400, 0, 0)) + body
    data = _voc_header() + body + b'\0'
    path = tmp_path / 'tape.voc'
    path.write_bytes(data)
    assert GenericVOC.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(CPCVOC, FormatMatch.FULL_MATCH)]
    rom = CPCVOC(path)
    check_ids(rom, data)
    header = rom.headers[CPCVOCHeader.META.name]
    assert header['Version'].value == (1, 10)
    assert header['Data Offset'].value == 0x1a

    renamed = tmp_path / 'tape.dump'
    renamed.write_bytes(data)
    assert CPCVOC.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('body', (
    b'\0',
    _voc_block(1, bytes((231, 0)) + bytes((128,)) * 1000),
    _voc_block(1, bytes((231, 1)) + bytes(16)) + _voc_block(2, bytes(8)),
    _voc_block(3, b'\x00\x00\xe7') + _voc_block(5, b'comments\x00'),
))
def test_voc_without_cpc_signal(tmp_path: Path, body: bytes) -> None:
    path = tmp_path / 'non-cpc.voc'
    path.write_bytes(_voc_header() + body)
    assert CPCVOC.file_match(path) is FormatMatch.NO_MATCH
    assert CPCVOC(path).headers[CPCVOCHeader.META.name]['Version'].value == (1, 10)


def test_voc_invalid_crc(tmp_path: Path) -> None:
    path = tmp_path / 'bad-crc.voc'
    path.write_bytes(_voc_header() + _voc_block(1, bytes((231, 0)) + _cpc_signal(0x2c, valid_crc=False)))
    assert CPCVOC.file_match(path) is FormatMatch.NO_MATCH


def test_invalid_voc(tmp_path: Path) -> None:
    bad = tmp_path / 'bad.voc'
    bad.write_bytes(_voc_header(checksum=False))
    assert CPCVOC.file_match(bad) is FormatMatch.BAD_STRUCTURE

    bad_off = tmp_path / 'bad_off.voc'
    bad_off.write_bytes(_voc_header(offset=0x10))
    assert CPCVOC.file_match(bad_off) is FormatMatch.BAD_STRUCTURE

    truncated = tmp_path / 'truncated.voc'
    truncated.write_bytes(_voc_header() + b'\x01\x02\0\0\x00')
    assert CPCVOC.file_match(truncated) is FormatMatch.BAD_STRUCTURE

    partial_frame = tmp_path / 'partial_frame.voc'
    partial_frame.write_bytes(_voc_header() + _voc_block(9, pack('<IBBHI', 40000, 16, 1, 4, 0) + bytes(1)))
    assert CPCVOC.file_match(partial_frame) is FormatMatch.BAD_STRUCTURE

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


def _cpc_csw_pulses(sync: int, *, valid_crc: bool = True) -> bytes:
    data = bytes(range(256))
    checksum = (crc_hqx(data, 0xffff) ^ 0xffff) ^ (not valid_crc)
    record = bytes((sync,)) + data + checksum.to_bytes(2, 'big') + b'\xff' * 4
    bits = [1] * 300 + [0] + [(byte >> bit) & 1 for byte in record for bit in range(7, -1, -1)]
    return bytes(pulse for bit in bits for pulse in (13 + bit * 13, 13 + bit * 13))


def _csw_v1(payload: bytes, *, sample_rate: int = 44_100) -> bytes:
    return CSW_MAGIC + pack('<BBHBB3x', 1, 1, sample_rate, 1, 0) + payload


def _csw_v2(payload: bytes, *, sample_rate: int = 44_100, compression: int = 2) -> bytes:
    body = zlib.compress(payload) if compression == 2 else payload
    return CSW_MAGIC + pack('<BBIIBBB16s', 2, 0, sample_rate, len(payload), compression, 1, 0, b'frit-test'.ljust(16, b'\0')) + body


@pytest.mark.parametrize(('sync', 'version'), ((0x2c, 1), (0x16, 2)))
def test_cpc_csw(tmp_path: Path, sync: int, version: int) -> None:
    pulses = _cpc_csw_pulses(sync)
    data = _csw_v1(pulses) if version == 1 else _csw_v2(pulses)
    path = tmp_path / 'tape.csw'
    path.write_bytes(data)
    assert GenericCSW.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(CPCCSW, FormatMatch.FULL_MATCH)]
    rom = CPCCSW(path)
    check_ids(rom, data)
    header = rom.headers[CSWHeader.META.name]
    assert header['Version'].value == ('1.1' if version == 1 else '2.0')
    assert header['Sample Rate'].value == 44_100
    assert header['Compression'].value == ('RLE' if version == 1 else 'Z-RLE')

    renamed = tmp_path / 'tape.dump'
    renamed.write_bytes(data)
    assert CPCCSW.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


def test_cpc_csw_non_matching_and_invalid(tmp_path: Path) -> None:
    bad_crc = tmp_path / 'bad-crc.csw'
    bad_crc.write_bytes(_csw_v1(_cpc_csw_pulses(0x2c, valid_crc=False)))
    assert CPCCSW.file_match(bad_crc) is FormatMatch.NO_MATCH
    assert FORMAT_REGISTRY.detect_format(bad_crc) == [(GenericCSW, FormatMatch.FULL_MATCH)]

    non_cpc = tmp_path / 'non-cpc.csw'
    non_cpc.write_bytes(_csw_v1(bytes((20,)) * 64))
    assert CPCCSW.file_match(non_cpc) is FormatMatch.NO_MATCH

    bad_zrle = tmp_path / 'bad-zrle.csw'
    bad_zrle.write_bytes(CSW_MAGIC + pack('<BBIIBBB16s', 2, 0, 44_100, 10, 2, 0, 0, b'') + b'\xff\xff\xff')
    assert CPCCSW.file_match(bad_zrle) is FormatMatch.BAD_STRUCTURE


def _mfm_encode(data: bytes) -> bytes:
    out = bytearray()
    for byte in data:
        hi = byte >> 4
        lo = byte & 0x0f
        enc_hi = ((hi & 8) << 3) | ((hi & 4) << 2) | ((hi & 2) << 1) | (hi & 1)
        enc_lo = ((lo & 8) << 3) | ((lo & 4) << 2) | ((lo & 2) << 1) | (lo & 1)
        out.append(enc_hi)
        out.append(enc_lo)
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


@pytest.mark.parametrize(('iftype', 'first_sec'), ((0x06, 1), (0x07, 0xc1), (0x07, 0x41)))
def test_cpc_mfm(tmp_path: Path, iftype: int, first_sec: int) -> None:
    track0 = _mfm_track(0, 0, [(first_sec + i, bytes(0x200)) for i in range(9)])
    data = _mfm_image([(0, 0, track0)], iftype=iftype)
    path = tmp_path / 'disk.mfm'
    path.write_bytes(data)
    assert GenericMFM.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(CPCMFM, FormatMatch.FULL_MATCH)]
    rom = CPCMFM(path)
    check_ids(rom, data)
    header = rom.headers[CPCMFMHeader.META.name]
    assert header['Tracks'].value == 1
    assert header['Sides'].value == 1
    assert header['RPM'].value == 300

    renamed = tmp_path / 'disk.dump'
    renamed.write_bytes(data)
    assert CPCMFM.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


def test_cpc_mfm_rejects_non_cpc(tmp_path: Path) -> None:
    track0 = _mfm_track(0, 0, [(1 + i, bytes(0x200)) for i in range(9)])
    data = _mfm_image([(0, 0, track0)], iftype=0x07)
    path = tmp_path / 'generic.mfm'
    path.write_bytes(data)
    assert CPCMFM.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(path) == [(GenericMFM, FormatMatch.FULL_MATCH)]


def test_cpc_mfm_cpm_filesystem(tmp_path: Path) -> None:
    payload = b'HELLO FROM MFM!'
    # AMSDOS Data format: track 0 sectors 0xC1-0xC9, directory in blocks 0-1, data in block 2 (sectors 0xC5-0xC6).
    dir_entry = (
        bytes((0,)) + b'HELLO   TXT' + bytes((0, 0, 0, 1, 2)) + bytes(15)
    ).ljust(0x400, b'\xe5')
    block2 = payload.ljust(0x400, b'\0')
    sectors: list[tuple[int, bytes]] = [
        (0xc1, dir_entry[:0x200]),
        (0xc2, dir_entry[0x200:0x400]),
        (0xc3, b'\xe5' * 0x200),
        (0xc4, b'\xe5' * 0x200),
        (0xc5, block2[:0x200]),
        (0xc6, block2[0x200:0x400]),
        (0xc7, bytes(0x200)),
        (0xc8, bytes(0x200)),
        (0xc9, bytes(0x200)),
    ]
    data = _mfm_image([(0, 0, _mfm_track(0, 0, sectors))], iftype=0x06)
    path = tmp_path / 'cpm.mfm'
    path.write_bytes(data)
    rom = CPCMFM(path)
    assert rom.filesystem is not None
    assert rom.info['filesystem'] == 'CP/M (Data format)'
    assert rom.info['files'] == ('HELLO.TXT',)
    assert rom['fs0'] is rom.filesystem
    assert rom['data'] is rom.filesystem
    node = rom.filesystem.children['HELLO.TXT']
    assert isinstance(node, ROMFSFile)
    assert node.read()[:len(payload)] == payload


def _td0_image(tracks: list[tuple[int, int, list[tuple[int, bytes]]]], *, sig: bytes = b'TD', sides: int = 1) -> bytes:
    body = pack('<2sBBBBBBBB', sig, 0, 0, 21, 0, 3, 0, 0, sides)
    out = bytearray(body + pack('<H', td0_crc(body)))
    if sig == b'td':
        out.extend(b'\x01\x02\x03')
        return bytes(out)
    for cyl, head, sectors in tracks:
        out.extend(bytes((len(sectors), cyl, head, 0)))
        for sec_id, payload in sectors:
            size_code = (len(payload) >> 7).bit_length() - 1
            out.extend(bytes((cyl, head, sec_id, size_code, 0, 0)))
            block = b'\x00' + payload
            out.extend(pack('<H', len(block)) + block)
    out.append(0xff)
    return bytes(out)


@pytest.mark.parametrize('first_sec', (0xc1, 0x41))
def test_cpc_td0(tmp_path: Path, first_sec: int) -> None:
    sectors = [(first_sec + i, bytes(0x200)) for i in range(9)]
    data = _td0_image([(0, 0, sectors)])
    path = tmp_path / 'disk.td0'
    path.write_bytes(data)
    assert GenericTD0.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(CPCTD0, FormatMatch.FULL_MATCH)]
    rom = CPCTD0(path)
    check_ids(rom, data)
    header = rom.headers[CPCTD0Header.META.name]
    assert header['Version'].value == '2.1'
    assert header['Sides'].value == 1
    assert header['Advanced Compression'].value is False

    renamed = tmp_path / 'disk.dump'
    renamed.write_bytes(data)
    assert CPCTD0.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


def test_cpc_td0_rejects_non_cpc_and_advanced(tmp_path: Path) -> None:
    generic = tmp_path / 'generic.td0'
    generic.write_bytes(_td0_image([(0, 0, [(1 + i, bytes(0x200)) for i in range(9)])]))
    assert CPCTD0.file_match(generic) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(generic) == [(GenericTD0, FormatMatch.FULL_MATCH)]

    advanced = tmp_path / 'adv.td0'
    advanced.write_bytes(_td0_image([], sig=b'td'))
    assert CPCTD0.file_match(advanced) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(advanced) == [(GenericTD0, FormatMatch.FULL_MATCH)]
    assert TD0Header(BytesIO(advanced.read_bytes())).advanced_compression is True


def test_cpc_td0_cpm_filesystem(tmp_path: Path) -> None:
    payload = b'HELLO FROM TD0!'
    dir_entry = (
        bytes((0,)) + b'HELLO   TXT' + bytes((0, 0, 0, 1, 2)) + bytes(15)
    ).ljust(0x400, b'\xe5')
    block2 = payload.ljust(0x400, b'\0')
    sectors: list[tuple[int, bytes]] = [
        (0xc1, dir_entry[:0x200]),
        (0xc2, dir_entry[0x200:0x400]),
        (0xc3, b'\xe5' * 0x200),
        (0xc4, b'\xe5' * 0x200),
        (0xc5, block2[:0x200]),
        (0xc6, block2[0x200:0x400]),
        (0xc7, bytes(0x200)),
        (0xc8, bytes(0x200)),
        (0xc9, bytes(0x200)),
    ]
    data = _td0_image([(0, 0, sectors)])
    path = tmp_path / 'cpm.td0'
    path.write_bytes(data)
    rom = CPCTD0(path)
    assert rom.filesystem is not None
    assert rom.info['filesystem'] == 'CP/M (Data format)'
    assert rom.info['files'] == ('HELLO.TXT',)
    assert rom['fs0'] is rom.filesystem
    assert rom['data'] is rom.filesystem
    node = rom.filesystem.children['HELLO.TXT']
    assert isinstance(node, ROMFSFile)
    assert node.read()[:len(payload)] == payload
