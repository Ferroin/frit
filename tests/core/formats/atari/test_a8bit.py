# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Atari 8-bit computer ROM formats.

   The synthetic CAR images follow the Atari800 CART specification
   (DOC/cart.txt): 16-byte header starting with `CART`, big-endian
   32-bit cartridge type ID, big-endian 32-bit ROM checksum, and 4
   zero reserved bytes, followed by the raw cartridge ROM data.'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.formats.atari.a8bit import (
    ATARI_8BIT,
    Atari8BitATR,
    Atari8BitATX,
    Atari8BitBAS,
    Atari8BitCAR,
    Atari8BitCARHeader,
    Atari8BitCAS,
    Atari8BitDCM,
    Atari8BitXEX,
    _looks_like_atari_basic,
    _validate_xex_segments,
    decode_dcm_to_atr,
)
lazy from frit.core.rom.magnetic.base import MagneticMedia
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from pathlib import Path


def _car(cart_type: int, payload: bytes, *, magic: bytes = b'CART', checksum: int | None = None) -> bytes:
    '''Build a synthetic Atari 8-bit CAR image.'''
    if checksum is None:
        checksum = sum(payload) & 0xffff_ffff
    header = magic + cart_type.to_bytes(4, 'big') + checksum.to_bytes(4, 'big') + b'\x00\x00\x00\x00'
    return header + payload


@pytest.mark.parametrize('cart_type, expected_name, size', (
    (1, 'Standard 8 KB cartridge', 8 * 1024),
    (2, 'Standard 16 KB cartridge', 16 * 1024),
    (18, 'Bounty Bob Strikes Back 40 KB cartridge', 40 * 1024),
    (21, 'Right slot 8 KB cartridge', 8 * 1024),
    (57, 'Standard 2 KB cartridge', 2 * 1024),
    (58, 'Standard 4 KB cartridge', 4 * 1024),
    (160, 'JRC64 cartridge (interleaved)', 64 * 1024),
))
def test_car_valid(cart_type: int, expected_name: str, size: int, tmp_path: Path) -> None:
    '''Valid Atari 8-bit CAR images MUST match and expose their parsed header metadata.'''
    payload = bytes(range(256)) * (size // 256)
    data = _car(cart_type, payload)
    path = tmp_path / 'game.car'
    path.write_bytes(data)

    assert Atari8BitCAR.file_match(path) == FormatMatch.FULL_MATCH
    assert ATARI_8BIT.file_match(path) == FormatMatch.FULL_MATCH

    rom = Atari8BitCAR(path)
    header = rom.headers['CAR Header']
    assert header['Cartridge Type ID'].value == cart_type
    assert header['Cartridge Type'].value == expected_name
    assert header['ROM Size'].value == size
    assert header['Checksum'].value == (sum(payload) & 0xffff_ffff)
    check_ids(rom, data)
    assert canonical_files(rom) == {'.rom': payload}


@pytest.mark.parametrize('cart_type, payload_size, magic, expected', (
    (4, 32 * 1024, b'CART', FormatMatch.PARTIAL_STRUCTURE_MATCH),       # Atari 5200 type
    (19, 8 * 1024, b'CART', FormatMatch.PARTIAL_STRUCTURE_MATCH),       # Atari 5200 type
    (999, 8 * 1024, b'CART', FormatMatch.PARTIAL_STRUCTURE_MATCH),      # unknown type
    (1, 16 * 1024, b'CART', FormatMatch.PARTIAL_STRUCTURE_MATCH),       # payload size mismatch
    (1, 8 * 1024, b'NOPE', FormatMatch.BAD_STRUCTURE),                  # wrong magic
))
def test_car_rejected(cart_type: int, payload_size: int, magic: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''CAR images with invalid magic, non-8-bit types, or mismatched sizes MUST NOT match.'''
    path = tmp_path / 'bad.car'
    path.write_bytes(_car(cart_type, b'\x00' * payload_size, magic=magic))
    assert Atari8BitCAR.file_match(path) == expected


def test_car_header_unknown_type_direct(tmp_path: Path) -> None:
    '''Atari8BitCARHeader MUST report unknown types and invalid size cleanly when parsed directly.'''
    path = tmp_path / 'unknown.car'
    path.write_bytes(_car(999, b'\x00' * (8 * 1024)))
    with path.open('rb') as f:
        header = Atari8BitCARHeader(f)
        assert not header['Cartridge Type ID'].valid
        assert header['Cartridge Type'].value == 'Unknown (999)'
        assert header['ROM Size'].value == 0
        assert not header['ROM Size'].valid


def _atr(payload: bytes, *, sector_size: int = 128, flags: int = 0, magic: bytes = b'\x96\x02', pars: int | None = None) -> bytes:
    '''Build a synthetic Atari 8-bit ATR disk image.'''
    if pars is None:
        pars = len(payload) // 16
    pars_low = pars & 0xffff
    pars_high = (pars >> 16) & 0xff
    header = (
        magic
        + pars_low.to_bytes(2, 'little')
        + sector_size.to_bytes(2, 'little')
        + bytes([pars_high])
        + b'\x00\x00\x00\x00'
        + b'\x00\x00\x00\x00'
        + bytes([flags])
    )
    return header + payload


@pytest.mark.parametrize('sector_size, payload_size, flags', (
    (128, 720 * 128, 0),            # standard single-density (90 KiB)
    (128, 1040 * 128, 1),           # enhanced-density (130 KiB), write-protected
    (256, 3 * 128 + 717 * 256, 0),  # double-density (180 KiB)
    (512, 16 * 512, 0),             # 512-byte sectors
))
def test_atr_valid(sector_size: int, payload_size: int, flags: int, tmp_path: Path) -> None:
    '''Valid ATR disk images MUST match and expose parsed header metadata.'''
    payload = bytes(range(256)) * (payload_size // 256) + b'\x00' * (payload_size % 256)
    data = _atr(payload, sector_size=sector_size, flags=flags)
    path = tmp_path / 'disk.atr'
    path.write_bytes(data)

    assert Atari8BitATR.file_match(path) == FormatMatch.FULL_MATCH
    assert ATARI_8BIT.file_match(path) == FormatMatch.FULL_MATCH

    rom = Atari8BitATR(path)
    assert rom.media == MagneticMedia.FLOPPY_525
    header = rom.headers['ATR Header']
    assert header['Sector Size'].value == sector_size
    assert header['Data Size'].value == payload_size
    assert header['Write Protected'].value is bool(flags & 0x01)
    check_ids(rom, data)


@pytest.mark.parametrize('sector_size, payload_size, pars, magic, expected', (
    (64, 720 * 128, None, b'\x96\x02', FormatMatch.PARTIAL_STRUCTURE_MATCH),      # invalid sector size
    (128, 720 * 128, 0, b'\x96\x02', FormatMatch.PARTIAL_STRUCTURE_MATCH),        # zero paragraphs (< 128 bytes)
    (128, 720 * 128, 100, b'\x96\x02', FormatMatch.PARTIAL_STRUCTURE_MATCH),      # paragraph count mismatch
    (128, 720 * 128, None, b'\x00\x00', FormatMatch.BAD_STRUCTURE),               # wrong magic
))
def test_atr_rejected(
    sector_size: int,
    payload_size: int,
    pars: int | None,
    magic: bytes,
    expected: FormatMatch,
    tmp_path: Path,
) -> None:
    '''ATR images with invalid magic, sector size, or paragraph count MUST NOT match.'''
    path = tmp_path / 'bad.atr'
    path.write_bytes(_atr(b'\x00' * payload_size, sector_size=sector_size, pars=pars, magic=magic))
    assert Atari8BitATR.file_match(path) == expected


def _atx(
    payload: bytes = b'\x00' * 64,
    *,
    magic: bytes = b'AT8X',
    version: int = 1,
    density: int = 0,
    start: int = 48,
    end: int | None = None,
) -> bytes:
    '''Build a synthetic Atari 8-bit VAPI/ATX disk image.'''
    if end is None:
        end = 48 + len(payload)
    header = (
        magic
        + version.to_bytes(2, 'little')
        + (1).to_bytes(2, 'little')
        + (0).to_bytes(2, 'little')
        + (0).to_bytes(2, 'little')
        + (0).to_bytes(4, 'little')
        + (0).to_bytes(2, 'little')
        + bytes([density, 0])
        + (0).to_bytes(4, 'little')
        + (0).to_bytes(2, 'little')
        + (0).to_bytes(2, 'little')
        + start.to_bytes(4, 'little')
        + end.to_bytes(4, 'little')
        + b'\x00' * 12
    )
    return header + payload


@pytest.mark.parametrize('density, expected_name, end', (
    (0, 'Single', None),
    (1, 'Enhanced', None),
    (2, 'Double', 0),
))
def test_atx_valid(density: int, expected_name: str, end: int | None, tmp_path: Path) -> None:
    '''Valid ATX disk images MUST match and expose parsed header metadata.'''
    data = _atx(density=density, end=end)
    path = tmp_path / 'disk.atx'
    path.write_bytes(data)

    assert Atari8BitATX.file_match(path) == FormatMatch.FULL_MATCH
    assert ATARI_8BIT.file_match(path) == FormatMatch.FULL_MATCH

    rom = Atari8BitATX(path)
    assert rom.media == MagneticMedia.FLOPPY_525
    header = rom.headers['ATX Header']
    assert header['Version'].value == 1
    assert header['Density'].value == expected_name
    assert header['Start Data Offset'].value == 48
    check_ids(rom, data)


@pytest.mark.parametrize('magic, version, density, start, end, expected', (
    (b'NOPE', 1, 0, 48, None, FormatMatch.BAD_STRUCTURE),
    (b'AT8X', 2, 0, 48, None, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'AT8X', 1, 9, 48, None, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'AT8X', 1, 0, 16, None, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'AT8X', 1, 0, 48, 9999, FormatMatch.PARTIAL_STRUCTURE_MATCH),
))
def test_atx_rejected(
    magic: bytes,
    version: int,
    density: int,
    start: int,
    end: int | None,
    expected: FormatMatch,
    tmp_path: Path,
) -> None:
    '''ATX images with invalid header fields or out-of-bounds offsets MUST NOT match.'''
    path = tmp_path / 'bad.atx'
    path.write_bytes(_atx(magic=magic, version=version, density=density, start=start, end=end))
    assert Atari8BitATX.file_match(path) == expected


def _dcm_single_pass(
    records: bytes,
    *,
    archive_type: int = 0xfa,
    density: int = 0,
    pass_num: int = 1,
    final: bool = True,
) -> bytes:
    '''Build a synthetic single-pass DiskComm (DCM) archive.'''
    flags = (0x80 if final else 0) | ((density & 0x03) << 5) | (pass_num & 0x1f)
    return bytes([archive_type, flags]) + records


@pytest.mark.parametrize('archive_type, expected_type, density, expected_density', (
    (0xfa, 'Single-file', 0, 'Single'),
    (0xf9, 'Multi-file', 2, 'Enhanced'),
    (0xfa, 'Single-file', 1, 'Double'),
))
def test_dcm_valid(archive_type: int, expected_type: str, density: int, expected_density: str, tmp_path: Path) -> None:
    '''Valid DCM archives MUST match and expose parsed header metadata.'''
    sec_size = 256 if density == 1 else 128
    # Sector 1 uncompressed (0x47), followed by pass terminator (0x45)
    records = (1).to_bytes(2, 'little') + bytes([0x47]) + bytes(range(sec_size)) + (0).to_bytes(2, 'little') + bytes([0x45])
    data = _dcm_single_pass(records, archive_type=archive_type, density=density)
    path = tmp_path / 'disk.dcm'
    path.write_bytes(data)

    assert Atari8BitDCM.file_match(path) == FormatMatch.FULL_MATCH
    assert ATARI_8BIT.file_match(path) == FormatMatch.FULL_MATCH

    rom = Atari8BitDCM(path)
    assert rom.media == MagneticMedia.FLOPPY_525
    header = rom.headers['DCM Header']
    assert header['Archive Type'].value == expected_type
    assert header['Pass Number'].value == 1
    assert header['Density'].value == expected_density
    assert header['Final Pass'].value is True
    check_ids(rom, data)


@pytest.mark.parametrize('data, expected', (
    (b'\x00\x81\x01\x00\x45', FormatMatch.BAD_STRUCTURE),                                   # wrong magic
    (_dcm_single_pass(b'\x01\x00\x45', pass_num=2), FormatMatch.PARTIAL_STRUCTURE_MATCH),   # pass != 1
    (_dcm_single_pass(b'\x01\x00\x45', density=3), FormatMatch.PARTIAL_STRUCTURE_MATCH),    # invalid density
    (_dcm_single_pass(b'\x01\x00\x4f'), FormatMatch.PARTIAL_STRUCTURE_MATCH),               # invalid record type
    (_dcm_single_pass(b'\x01\x00\x47\x00\x00'), FormatMatch.PARTIAL_STRUCTURE_MATCH),       # truncated record
))
def test_dcm_rejected(data: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''Malformed DCM archives MUST NOT match.'''
    path = tmp_path / 'bad.dcm'
    path.write_bytes(data)
    assert Atari8BitDCM.file_match(path) == expected


def test_dcm_to_atr_conversion(tmp_path: Path) -> None:
    '''Converting DCM to ATR MUST decode all sector coding types and produce a valid ATR image.'''
    # Sector 1: uncompressed (0x47 | 0x80 -> consecutive sector follows)
    sec1 = bytes(range(128))
    # Sector 2: modify begin (0x41 | 0x80): overwrite indices 2, 1, 0 with 0xaa, 0xbb, 0xcc
    sec2 = bytearray(sec1)
    sec2[0:3] = b'\xcc\xbb\xaa'
    # Sector 3: same as previous (0x46 | 0x80)
    sec3 = bytes(sec2)
    # Sector 4: DOS sector (0x42 | 0x80): 5 bytes at 123..127, 0..122 filled with first of those 5
    sec4 = bytes([0x55]) * 123 + b'\x55\x01\x02\x03\x04'
    # Sector 5: RLE (0x43 | 0x80): 2 literal bytes (0xde, 0xad), then fill up to 128 with 0x77
    sec5 = b'\xde\xad' + bytes([0x77]) * 126
    # Sector 6: modify end (0x44): overwrite from index 124 to 128 with b'\x11\x22\x33\x44'
    sec6 = bytearray(sec5)
    sec6[124:128] = b'\x11\x22\x33\x44'

    records = (
        (1).to_bytes(2, 'little')
        + bytes([0x47 | 0x80]) + sec1
        + bytes([0x41 | 0x80, 2, 0xaa, 0xbb, 0xcc])
        + bytes([0x46 | 0x80])
        + bytes([0x42 | 0x80]) + b'\x55\x01\x02\x03\x04'
        + bytes([0x43 | 0x80, 2, 0xde, 0xad, 128, 0x77])
        + bytes([0x44, 124]) + b'\x11\x22\x33\x44'
        + (0).to_bytes(2, 'little') + bytes([0x45])
    )
    dcm_path = tmp_path / 'disk.dcm'
    dcm_path.write_bytes(_dcm_single_pass(records, density=0))

    dcm_rom = Atari8BitDCM(dcm_path)
    atr_path = tmp_path / 'disk.atr'
    Atari8BitATR.convert(dcm_rom, atr_path)

    assert Atari8BitATR.file_match(atr_path) == FormatMatch.FULL_MATCH
    atr_bytes = atr_path.read_bytes()
    assert len(atr_bytes) == 16 + 720 * 128
    assert atr_bytes[16:16 + 128] == sec1
    assert atr_bytes[16 + 128:16 + 256] == bytes(sec2)
    assert atr_bytes[16 + 256:16 + 384] == sec3
    assert atr_bytes[16 + 384:16 + 512] == sec4
    assert atr_bytes[16 + 512:16 + 640] == sec5
    assert atr_bytes[16 + 640:16 + 768] == bytes(sec6)


def test_dcm_multipass_preserves_sector_buffer(tmp_path: Path) -> None:
    '''Multi-pass DCM archives MUST preserve the sector buffer across pass boundaries.'''
    sec1 = bytes(range(128))
    # Pass 1 writes sector 1 uncompressed (0x47) and terminates with 0x45 (not final)
    pass1 = _dcm_single_pass(
        (1).to_bytes(2, 'little') + bytes([0x47]) + sec1 + (0).to_bytes(2, 'little') + bytes([0x45]),
        density=0,
        pass_num=1,
        final=False,
    )
    # Pass 2 starts with 0x46 (same as previous), then 0x41 (modify begin), then 0x44 (modify end)
    sec2 = sec1
    sec3 = bytearray(sec2)
    sec3[0:2] = b'\xfe\xed'
    sec4 = bytearray(sec3)
    sec4[126:128] = b'\xca\xfe'
    pass2 = _dcm_single_pass(
        (2).to_bytes(2, 'little')
        + bytes([0x46 | 0x80])
        + bytes([0x41 | 0x80, 1, 0xed, 0xfe])
        + bytes([0x44, 126]) + b'\xca\xfe'
        + (0).to_bytes(2, 'little') + bytes([0x45]),
        density=0,
        pass_num=2,
        final=True,
    )
    dcm_path = tmp_path / 'multipass.dcm'
    dcm_path.write_bytes(pass1 + pass2)

    assert Atari8BitDCM.file_match(dcm_path) == FormatMatch.FULL_MATCH
    atr_path = tmp_path / 'multipass.atr'
    Atari8BitATR.convert(Atari8BitDCM(dcm_path), atr_path)
    atr_bytes = atr_path.read_bytes()
    assert atr_bytes[16:16 + 128] == sec1
    assert atr_bytes[16 + 128:16 + 256] == sec2
    assert atr_bytes[16 + 256:16 + 384] == bytes(sec3)
    assert atr_bytes[16 + 384:16 + 512] == bytes(sec4)


def _cas_chunk(chunk_type: bytes, data: bytes = b'', aux: int = 0) -> bytes:
    '''Build a single A8CAS chunk.'''
    return chunk_type + len(data).to_bytes(2, 'little') + aux.to_bytes(2, 'little') + data


def test_cas_valid(tmp_path: Path) -> None:
    '''Valid CAS cassette images MUST match and expose parsed header metadata.'''
    desc = b'Test Tape'
    data = (
        _cas_chunk(b'FUJI', desc)
        + _cas_chunk(b'baud', b'', aux=600)
        + _cas_chunk(b'data', b'\x55\x55\xfc' + b'\x00' * 128 + b'\x00', aux=100)
    )
    path = tmp_path / 'tape.cas'
    path.write_bytes(data)

    assert Atari8BitCAS.file_match(path) == FormatMatch.FULL_MATCH
    assert ATARI_8BIT.file_match(path) == FormatMatch.FULL_MATCH

    rom = Atari8BitCAS(path)
    assert rom.media == MagneticMedia.COMPACT_CASSETTE
    assert rom.headers['CAS Header']['Description Length'].value == len(desc)
    check_ids(rom, data)


@pytest.mark.parametrize('data, expected', (
    (_cas_chunk(b'NOPE', b''), FormatMatch.BAD_STRUCTURE),                              # wrong magic
    (b'FUJI\xff\x00\x00\x00', FormatMatch.PARTIAL_STRUCTURE_MATCH),                     # FUJI length exceeds EOF
    (_cas_chunk(b'FUJI', b'') + b'XXXX\x00\x00\x00\x00', FormatMatch.PARTIAL_STRUCTURE_MATCH),  # unknown chunk
    (_cas_chunk(b'FUJI', b'') + b'data\x10\x00\x00\x00\x01', FormatMatch.PARTIAL_STRUCTURE_MATCH),  # truncated chunk
    (_cas_chunk(b'FUJI', b'') + b'baud', FormatMatch.PARTIAL_STRUCTURE_MATCH),          # trailing partial chunk header
))
def test_cas_rejected(data: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''Malformed CAS files MUST NOT match.'''
    path = tmp_path / 'bad.cas'
    path.write_bytes(data)
    assert Atari8BitCAS.file_match(path) == expected


def _xex_segment(start: int, payload: bytes, *, prefix: bool = False) -> bytes:
    '''Build a single XEX load segment.'''
    end = start + len(payload) - 1
    return (b'\xff\xff' if prefix else b'') + start.to_bytes(2, 'little') + end.to_bytes(2, 'little') + payload


@pytest.mark.parametrize('name', ('prog.xex', 'prog.com', 'prog.exe'))
def test_xex_valid(name: str, tmp_path: Path) -> None:
    '''Valid XEX executables with multiple segments and run vector MUST match.'''
    data = (
        b'\xff\xff'
        + _xex_segment(0x2000, b'\xa9\x00\x60')
        + _xex_segment(0x02e0, (0x2000).to_bytes(2, 'little'), prefix=True)
    )
    path = tmp_path / name
    path.write_bytes(data)

    assert Atari8BitXEX.file_match(path) == FormatMatch.FULL_MATCH
    assert ATARI_8BIT.file_match(path) == FormatMatch.FULL_MATCH

    rom = Atari8BitXEX(path)
    header = rom.headers['XEX Header']
    assert header['First Segment Start'].value == 0x2000
    assert header['First Segment End'].value == 0x2002
    check_ids(rom, data)


@pytest.mark.parametrize('data, expected', (
    (b'\x00\x00\x00\x20\x02\x20\xa9\x00\x60', FormatMatch.BAD_STRUCTURE),               # wrong magic
    (b'\xff\xff\xff\xff\x02\x20\x00', FormatMatch.BAD_STRUCTURE),                       # first start == 0xFFFF
    (b'\xff\xff\x10\x20\x00\x20\x00', FormatMatch.BAD_STRUCTURE),                       # end < start
    (b'\xff\xff\x00\x20\x10\x20\x00\x00', FormatMatch.BAD_STRUCTURE),                   # truncated payload
    (b'\xff\xff\x00\x20\x00\x20\x60\x00', FormatMatch.BAD_STRUCTURE),                   # trailing 1 byte
    (b'\xff\xff\x00\x20\x00\x20\x60\x00\x20', FormatMatch.BAD_STRUCTURE),               # trailing 2 bytes (no end)
))
def test_xex_rejected(data: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''Malformed XEX files MUST NOT match.'''
    path = tmp_path / 'bad.xex'
    path.write_bytes(data)
    assert Atari8BitXEX.file_match(path) == expected


def _bas(
    *,
    lomem: int = 0x0000,
    vntp: int = 0x0100,
    vntd: int = 0x0102,
    vvtp: int = 0x0103,
    stmtab: int = 0x010b,
    stmcur: int = 0x0115,
    starp: int = 0x0120,
    extra: int = 0,
) -> bytes:
    '''Build a synthetic Atari 8-bit tokenized BASIC program.'''
    header = b''.join(p.to_bytes(2, 'little') for p in (lomem, vntp, vntd, vvtp, stmtab, stmcur, starp))
    body_len = max(0, starp - vntp + extra)
    return header + b'\x00' * body_len


def test_bas_valid(tmp_path: Path) -> None:
    '''Valid tokenized Atari BASIC programs MUST produce a heuristic match.'''
    data = _bas()
    path = tmp_path / 'prog.bas'
    path.write_bytes(data)

    assert Atari8BitBAS.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert ATARI_8BIT.file_match(path) == FormatMatch.HEURISTIC_MATCH

    rom = Atari8BitBAS(path)
    check_ids(rom, data)


@pytest.mark.parametrize('data', (
    _bas(lomem=0x0001),        # non-zero LOMEM
    _bas(vntd=0x00ff),         # VNTD < VNTP
    _bas(stmtab=0x010a),       # (STMTAB - VVTP) % 8 != 0
    _bas(stmcur=0x010b),       # STMCUR == STMTAB (not strictly greater)
    _bas(extra=4),             # file size != 14 + (STARP - VNTP)
    b'\x00' * 32,              # zero-filled
))
def test_bas_rejected(data: bytes, tmp_path: Path) -> None:
    '''Files failing the Atari BASIC pointer table check MUST fall back to extension match.'''
    path = tmp_path / 'bad.bas'
    path.write_bytes(data)
    assert Atari8BitBAS.file_match(path) == FormatMatch.EXTENSION_MATCH


def test_direct_validator_edge_cases() -> None:
    '''Direct validator helpers MUST reject undersized or wrong-magic inputs.'''
    assert not _validate_xex_segments(BytesIO(b'\xff\xff\x00'))
    assert not _validate_xex_segments(BytesIO(b'\x00\x00\x00\x20\x00\x20\x00'))
    assert not _looks_like_atari_basic(b'\x00' * 10, 10)


def test_dcm_double_density_multipass_and_rle_256(tmp_path: Path) -> None:
    '''Double-density multi-pass DCM with 256-byte RLE, sector gaps, and >720 sectors MUST decode cleanly.'''
    # Pass 1 (non-final, double density):
    # - Sector 4: 1 literal byte (0xaa), then fill to 256 (encoded as pos=0) with 0xaa.
    # - Sector 5: 0 literal bytes (end=0), fill 1 byte (pos=1) with 0x00, then 255 literal bytes to 256 (end=0),
    #   followed immediately by 0x45 pass terminator.
    pass1_records = (
        (4).to_bytes(2, 'little')
        + bytes([0x43 | 0x80, 1, 0xaa, 0, 0xaa])
        + bytes([0x43 | 0x80, 0, 1, 0x00, 0]) + bytes(range(1, 256))
        + bytes([0x45])
    )
    # Pass 2 (final, double density): sector 721 (> 720) uncompressed, then 0x45 pass end.
    pass2_records = (
        (721).to_bytes(2, 'little')
        + bytes([0x47]) + (b'\x5a' * 256)
        + (0).to_bytes(2, 'little') + bytes([0x45])
    )
    dcm_data = (
        _dcm_single_pass(pass1_records, density=1, pass_num=1, final=False)
        + _dcm_single_pass(pass2_records, density=1, pass_num=2, final=True)
    )
    assert decode_dcm_to_atr(BytesIO(dcm_data), None) == (721, 256)

    out = BytesIO()
    assert decode_dcm_to_atr(BytesIO(dcm_data), out) == (721, 256)
    atr_bytes = out.getvalue()
    assert len(atr_bytes) == 16 + 3 * 128 + 718 * 256
    # Sector 4 is at offset 16 + 3 * 128
    sec4_off = 16 + 3 * 128
    assert atr_bytes[sec4_off:sec4_off + 256] == b'\xaa' * 256
    assert atr_bytes[sec4_off + 256:sec4_off + 512] == bytes(range(256))
    assert atr_bytes[-256:] == b'\x5a' * 256


@pytest.mark.parametrize('dcm_data', (
    b'',                                                                                    # empty stream (EOF)
    b'\x00\x81',                                                                            # invalid archive type
    _dcm_single_pass((1).to_bytes(2, 'little') + bytes([0x41, 128])),                       # 0x41 idx >= sector_size
    _dcm_single_pass((1).to_bytes(2, 'little') + bytes([0x44, 128])),                       # 0x44 idx >= sector_size
    _dcm_single_pass((1).to_bytes(2, 'little') + bytes([0x43, 2, 1, 2, 4, 0x00, 1])),       # RLE end < pos (!= 0)
    _dcm_single_pass((1).to_bytes(2, 'little') + bytes([0x43, 200])),                       # RLE end > sector_size
    _dcm_single_pass((1).to_bytes(2, 'little') + bytes([0x43, 4, 1, 2, 3, 4, 2])),          # RLE pos < end (!= 0)
    _dcm_single_pass((1).to_bytes(2, 'little') + bytes([0x43, 2, 1, 2, 200])),              # RLE pos > sector_size
    _dcm_single_pass(                                                                       # sector_no < current_sector
        (2).to_bytes(2, 'little') + bytes([0x46]) + (1).to_bytes(2, 'little') + bytes([0x46])
    ),
    _dcm_single_pass((0).to_bytes(2, 'little') + bytes([0x45]), final=False) + b'\xf9\x82', # mismatched pass block_type
    _dcm_single_pass((0).to_bytes(2, 'little') + bytes([0x45]), density=0, final=False)
    + _dcm_single_pass((0).to_bytes(2, 'little') + bytes([0x45]), density=1, pass_num=2, final=True),  # density changed
))
def test_dcm_decoder_errors(dcm_data: bytes) -> None:
    '''Malformed DCM streams MUST raise ValueError in decode_dcm_to_atr.'''
    with pytest.raises(ValueError):
        decode_dcm_to_atr(BytesIO(dcm_data))
