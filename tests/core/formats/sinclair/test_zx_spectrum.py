# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ZX Spectrum formats from the World of Spectrum format FAQ, the UDI and TZX specifications, libspectrum, and the CSW and zx-state specifications.

rcheevos master (src/rhash/hash.c) hashes ZX Spectrum images with whole-file MD5.
RetroArch master (tasks/task_database.c) uses a CRC-32 of the full contents for ordinary files.
'''

from hashlib import md5
from typing import TYPE_CHECKING
from zlib import compress, crc32

import pytest

from frit.core.formats.sinclair.zx_spectrum import FORMATS
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path

_PREFIX = 'sinclair-zx-spectrum-'


def _word(value: int, width: int = 2) -> bytes:
    return value.to_bytes(width, 'little')


def _chunk(tag: bytes, payload: bytes) -> bytes:
    return tag + _word(len(payload), 4) + payload


def _trd() -> bytes:
    image = bytearray(40 * 16 * 256)
    image[:16] = b'EXAMPLE C\x00\x80\x01\x00\x01\x00\x01'
    image[0x8e3] = 0x19
    image[0x8e7] = 0x10
    image[0x8f5:0x8fd] = b'TEST    '
    return bytes(image)


def _scl() -> bytes:
    image = b'SINCLAIR\x01EXAMPLE C\x00\x80\x01\x00\x01' + bytes(256)
    return image + _word(sum(image), 4)


def _udi(track: bytes = b'\x00\x01\x00\xa1\x01', *, version: int = 0) -> bytes:
    image = b'UDI!' + _word(16 + len(track), 4) + bytes((version,)) + bytes(7) + track
    return image + _word(crc32(image, 0xffffffff), 4)


def _z80_extended() -> bytes:
    header = _word(23) + _word(0x1234) + bytes(21)
    return bytes(30) + header + b'\xff\xff\x08' + bytes(16384)


def _sna() -> bytes:
    header = bytearray(27)
    header[23:25] = _word(0x4000)
    return bytes(header) + _word(0x1234) + bytes(49150)


def _sna_128(bank: int, remaining_banks: int) -> bytes:
    # 48K RAM follows the registers. PC, port 7FFD and the TR-DOS flag precede the remaining banks.
    return _sna() + _word(0x5678) + bytes((bank, 0)) + bytes(remaining_banks * 16384)


def _z80_runs(size: int) -> bytes:
    runs, remainder = divmod(size, 255)
    return b'\xed\xed\xff\x42' * runs + b'\x42' * remainder


def _z80_v1(ram: bytes) -> bytes:
    header = bytes(6) + _word(0x1234) + bytes(4) + b'\x20' + bytes(17)
    return header + ram + b'\0\xed\xed\0'


def _z80_page(ram: bytes) -> bytes:
    header = _word(23) + _word(0x1234) + bytes(21)
    return bytes(30) + header + _word(len(ram)) + b'\x08' + ram


def _mdos(tracks: int) -> bytes:
    image = bytearray(tracks * 2 * 9 * 512)
    image[192:202] = b'TEST      '
    image[204:208] = b'SDOS'
    return bytes(image)


def _zxs() -> bytes:
    body = b'SNAP' + _chunk(b'fmt ', bytes(8))
    return b'RIFF' + _word(len(body), 4) + body


# A data block comprising flag FF, one data byte (42) and Spectrum parity BD.
_TAPE_BLOCK = b'\xff\x42\xbd'
# A standard 19-byte program header with a ten-character filename and XOR parity.
_PROGRAM_HEADER = b'\0\0DEMO      ' + bytes(6) + b'\x03'
_TZX_HEADER = b'ZXTape!\x1a\x01\x14'
def _csw_pulses(block: bytes) -> bytes:
    out = bytearray([27] * 80 + [8, 9])
    for byte in block:
        for shift in range(7, -1, -1):
            pulse = 22 if (byte >> shift) & 1 else 11
            out.extend((pulse, pulse))
    return bytes(out)


_CSW_SIGNATURE = b'Compressed Square Wave\x1a'
_CSW_PULSES = _csw_pulses(_TAPE_BLOCK)
_CSW_V2 = (_CSW_SIGNATURE + b'\x02\0' + _word(44100, 4) + _word(3, 4)
           + b'\x02\x01\0' + b'Fixture'.ljust(16, b'\0') + compress(_CSW_PULSES))
_PZX_HEADER = _chunk(b'PZXT', b'\x01\0')
# DATA holds a bit count, tail pulse, pulse counts for zero and one, the pulse tables and one byte of data.
_PZX_DATA = _word(8, 4) + _word(945) + b'\x01\x01' + _word(855) + _word(1710) + b'\x42'
_FDI_HEADER = b'FDI\x01\x01\0\x01\0'
_SZX_HEADER = b'ZXST\x01\x05\x02\0'
_SLT_DIRECTORY = b'\0\0\0SLT\x01\0\x03\0\x01\0\0\0' + bytes(8) + b'x'
_Z80_UNCOMPRESSED = bytes(6) + _word(0x1234) + bytes(22 + 49152)
# The 12-byte TeleDisk 2.1 header has the CRC-16 0x2c90 in little-endian order.
def _td0() -> bytes:
    info = bytearray(256)
    info[227] = 0x16
    info[231] = 0x10
    info[245:253] = b'TESTDISK'
    out = bytearray(bytes.fromhex('54440000150003000001902c'))
    out.extend((16, 0, 0, 0))
    for sector in range(1, 17):
        payload = bytes(info) if sector == 9 else bytes(256)
        out.extend((0, 0, sector, 1, 0, 0))
        out.extend(_word(257) + b'\x00' + payload)
    out.append(0xff)
    return bytes(out)


_TD0 = _td0()


@pytest.mark.parametrize(('suffix', 'extension', 'image', 'field', 'expected'), (
    ('csw', 'csw', b'Compressed Square Wave\x1a\x01\x01\x44\xac\x01\x00\0\0\0' + _CSW_PULSES, 'sample_rate', 44100),
    ('csw', 'csw', _CSW_V2, 'pulse_count', 3),
    ('d40', 'd40', _mdos(40), 'volume_name', 'TEST'),
    ('d80', 'd80', _mdos(80), 'tracks', 80),
    ('fdi', 'fdi', b'FDI\x01\x01\0\x01\0\0\0\x1c\0\0\0' + bytes(6) + b'\x01' + bytes(7) + bytes(128), 'sectors', 1),
    ('fdi', 'fdi', _FDI_HEADER + _word(28) + _word(33) + bytes(2) + bytes(6) + b'\x01' + bytes(7)
     + b'Disk\0' + bytes(128), 'description', 'Disk'),
    ('hdf', 'hdf', b'RS-IDE\x1a\x10\x01\x80\0' + bytes(117 + 256), 'sector_size', 256),
    ('hdf', 'hdf', b'RS-IDE\x1a\x11\0\x16\x02' + bytes(523 + 512), 'data_offset', 534),
    ('img', 'img', bytes(819200), 'track_order', 'sequential sides'),
    ('ltp', 'ltp', b'\x01\0' + _TAPE_BLOCK, 'bad_parity_blocks', 0),
    ('mdr', 'mdr', bytes(5430) + b'\x01\0', 'write_protected', True),
    ('mgt', 'mgt', bytes(819200), 'track_order', 'alternating sides'),
    ('opd', 'opu', bytes(184320), 'sectors_per_track', 18),
    ('pzx', 'pzx', _chunk(b'PZXT', b'\x01\0Sample\0') + _chunk(b'PAUS', bytes(4)), 'title', 'Sample'),
    ('pzx', 'pzx', _PZX_HEADER + _chunk(b'DATA', _PZX_DATA), 'blocks', 1),
    ('sad', 'sad', b"Aley's disk backup" + b'\x01\x01\x01\x02' + bytes(128), 'sector_size', 128),
    ('scl', 'scl', _scl(), 'file_names', ('EXAMPLE.C',)),
    ('slt', 'z80', _z80_extended() + _SLT_DIRECTORY, 'level_records', 1),
    ('sna', 'sna', _sna(), 'program_counter', 0x1234),
    ('sna', 'sna', _sna_128(0, 5), 'program_counter', 0x5678),
    ('sna', 'sna', _sna_128(2, 6), 'ram_kib', 128),
    ('snp', 'snp', bytes(49152 + 10) + _word(0x1234) + bytes(19), 'program_counter', 0x1234),
    ('sp', 'sp', b'SP\x01\0\0\x40' + bytes(24) + _word(0x1234) + bytes(7), 'program_counter', 0x1234),
    ('spc', 'spc', b'\x01\0\xff\x42\x42', 'bad_parity_blocks', 0),
    ('sta', 'sta', b'\x01\0\xff\x42', 'blocks', 1),
    ('szx', 'szx', b'ZXST\x01\x05\x02\0' + _chunk(b'Z80R', bytes(22) + _word(0x1234) + bytes(13)),
     'program_counter', 0x1234),
    ('szx', 'szx', _SZX_HEADER + _chunk(b'RAMP', bytes(2) + b'\x05' + bytes(16384)), 'ram_pages', (5,)),
    ('tap', 'tap', b'\x03\0' + _TAPE_BLOCK, 'bad_parity_blocks', 0),
    ('tap', 'tap', _word(len(_PROGRAM_HEADER)) + _PROGRAM_HEADER, 'program_names', ('DEMO',)),
    ('td0', 'td0', _TD0, 'version', '2.1'),
    ('trd', 'trd', _trd(), 'file_names', ('EXAMPLE.C',)),
    ('tzx', 'tzx', b'ZXTape!\x1a\x01\x14\x10\xe8\x03\x03\0' + _TAPE_BLOCK, 'blocks', 1),
    ('tzx', 'tzx', _TZX_HEADER + b'\x13\x02' + _word(855) * 2 + b'\x10' + _word(1000)
     + _word(len(_PROGRAM_HEADER)) + _PROGRAM_HEADER, 'program_names', ('DEMO',)),
    ('udi', 'udi', _udi(), 'checksum_valid', True),
    ('udi', 'udi', _udi(b'\xe0' + _word(1) + bytes(9), version=1), 'track_types', (0xe0,)),
    ('udi', 'udi', _udi()[:-1] + bytes((_udi()[-1] ^ 0xff,)), 'checksum_valid', False),
    ('warajevo-tap', 'tap', _word(12, 4) + _word(12, 4) + b'\xff' * 4 + bytes(4) + b'\xff' * 4, 'blocks', 0),
    ('z80', 'z80', _Z80_UNCOMPRESSED, 'ram_kib', 48),
    ('z80', 'z80', _z80_extended(), 'program_counter', 0x1234),
    ('z80', 'z80', _z80_v1(_z80_runs(49152)), 'version', 1),
    ('z80', 'z80', _z80_page(_z80_runs(16384)), 'ram_pages', (8,)),
    ('z80em-tap', 'raw', bytes(48) + b'Raw tape sample\0\x03', 'pulse_bytes', 1),
    ('zxs', 'zxs', _zxs(), 'chunks', ('fmt ',)),
))
def test_registered_zx_spectrum_image(
    tmp_path: Path, suffix: str, extension: str, image: bytes, field: str, expected: object,
) -> None:
    '''Each concrete format detects and reads through the registry and preserves stored bytes for hashes.'''
    path = tmp_path / f'example.{extension}'
    path.write_bytes(image)
    fmt = FORMAT_REGISTRY.formats[_PREFIX + suffix]
    assert fmt in FORMATS
    assert FORMAT_REGISTRY['zx-spectrum-' + suffix] is fmt
    assert FORMAT_REGISTRY['spectrum-' + suffix] is fmt
    assert FORMAT_REGISTRY.match(fmt, path) >= FormatMatch.EXTENSION_MATCH
    rom = fmt(path)
    assert rom.info[field] == expected
    assert rom.hashes['retroachievements_hash'] == md5(image, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{crc32(image):08X}|crc'


@pytest.mark.parametrize(('suffix', 'extension', 'image'), (
    ('scl', 'scl', _scl()[:-1]),
    ('scl', 'scl', _scl()[:-4] + bytes(4)),
    ('fdi', 'fdi', _FDI_HEADER + bytes(2) + _word(14) + bytes(2)),
    ('fdi', 'fdi', _FDI_HEADER + bytes(2) + _word(21) + bytes(8) + b'\x01'),
    ('fdi', 'fdi', _FDI_HEADER + bytes(2) + _word(28) + bytes(8) + b'\x01' + bytes(7)),
    ('csw', 'csw', _CSW_SIGNATURE + b'\x03\0' + bytes(27)),
    ('csw', 'csw', _CSW_SIGNATURE + b'\x01\x01\x44\xac\x02' + bytes(5)),
    ('csw', 'csw', _CSW_V2[:25] + bytes(4) + _CSW_V2[29:]),
    ('pzx', 'pzx', _chunk(b'PZXT', b'\x02\0')),
    ('pzx', 'pzx', _chunk(b'PZXT', b'\x01')),
    ('pzx', 'pzx', _PZX_HEADER + _chunk(b'DATA', _PZX_DATA[:7])),
    ('pzx', 'pzx', _PZX_HEADER + _chunk(b'DATA', _PZX_DATA[:-1])),
    ('pzx', 'pzx', _PZX_HEADER + _chunk(b'PULS', bytes(1))),
    ('pzx', 'pzx', _PZX_HEADER + _chunk(b'PAUS', bytes(3))),
    ('pzx', 'pzx', _PZX_HEADER + _chunk(b'STOP', bytes(1))),
    ('fdi', 'fdi', b'FDI\0' + bytes(32)),
    ('tap', 'tap', b'\x05\0' + _TAPE_BLOCK),
    ('warajevo-tap', 'tap', _word(12, 4) * 2 + b'\xff' * 4 + _word(12, 4) * 2 + b'\x01\0\0\0'),
    ('z80', 'z80', _z80_extended()[:-1]),
    ('slt', 'slt', _z80_extended()),
    ('slt', 'slt', _Z80_UNCOMPRESSED),
    ('slt', 'slt', _z80_extended() + _SLT_DIRECTORY[:-1]),
    ('slt', 'slt', _z80_extended() + _SLT_DIRECTORY[:3] + b'BAD' + _SLT_DIRECTORY[6:]),
    ('szx', 'szx', _SZX_HEADER[:4] + b'\x02' + _SZX_HEADER[5:]),
    ('szx', 'szx', _SZX_HEADER + _chunk(b'Z80R', bytes(28))),
    ('szx', 'szx', _SZX_HEADER + _chunk(b'RAMP', bytes(2))),
    ('snp', 'snp', bytes(49152 + 20) + b'\x03' + bytes(10)),
    ('sp', 'sp', b'SP' + _word(1) + _word(0x3fff) + bytes(33)),
    ('udi', 'udi', _udi(b'\x03' + bytes(2))),
    ('udi', 'udi', _udi(b'')),
    ('z80', 'z80', _Z80_UNCOMPRESSED[:-1]),
    ('zxs', 'zxs', b'RIFF' + _word(4, 4) + b'SNAP'),
    ('sna', 'sna', _sna_128(2, 5)),
    ('sna', 'sna', _sna()[:23] + _word(0x3fff) + _sna()[25:]),
    ('sna', 'sna', _sna()[:25] + b'\x03' + _sna()[26:]),
    ('tap', 'tap', b'\x01\0\xff'),
    ('z80', 'z80', _z80_v1(_z80_runs(49151))),
    ('z80', 'z80', _z80_v1(b'\xed\xed\x00\x42')),
    ('z80', 'z80', _z80_v1(_z80_runs(49152))[:-1]),
    ('z80', 'z80', _z80_page(_z80_runs(16383))),
    ('z80', 'z80', _z80_page(b'\xed\xed\x05')),
    ('z80', 'z80', _z80_extended() + b'\xff\xff\x08' + bytes(16384)),
    ('z80', 'z80', bytes(30) + _word(24) + bytes(24)),
    ('zxs', 'zxs', _zxs()[:-1]),
    ('pzx', 'pzx', _chunk(b'PZXT', b'\x01\0') + b'DATA\x10\0\0\0'),
    ('tzx', 'tzx', b'ZXTape!\x1a\x01\x14\x10\xe8\x03\x03\0'),
))
def test_malformed_zx_spectrum_image(tmp_path: Path, suffix: str, extension: str, image: bytes) -> None:
    '''Corrupt structure is rejected even when a known extension is present.'''
    path = tmp_path / f'bad.{extension}'
    path.write_bytes(image)
    assert FORMAT_REGISTRY.match(FORMAT_REGISTRY.formats[_PREFIX + suffix], path) < FormatMatch.EXTENSION_MATCH


def test_warajevo_end_marker_in_unrelated_image(tmp_path: Path) -> None:
    '''An end marker at offset eight is insufficient to identify an unrelated image.'''
    path = tmp_path / 'legacy.sms'
    path.write_bytes(b'\xff' * 32768)
    fmt = FORMAT_REGISTRY.formats[_PREFIX + 'warajevo-tap']
    assert FORMAT_REGISTRY.match(fmt, path) < FormatMatch.EXTENSION_MATCH
    assert fmt not in {match[0] for match in FORMAT_REGISTRY.detect_format(path)}


def test_signature_without_extension(tmp_path: Path) -> None:
    '''A signed tape is detected independently of its extension, including in extension-free scans.'''
    path = tmp_path / 'example'
    path.write_bytes(_chunk(b'PZXT', b'\x01\0'))
    fmt = FORMAT_REGISTRY.formats[_PREFIX + 'pzx']
    assert FORMAT_REGISTRY.match(fmt, path) == FormatMatch.STRUCTURE_MATCH
    assert FORMAT_REGISTRY.match(fmt, path, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize(('suffix', 'image'), (
    ('ltp', b'\x01\0' + _TAPE_BLOCK),
    ('spc', b'\x01\0\xff\x42\x42'),
    ('sta', b'\x01\0\xff\x42'),
))
def test_tape_conversion(tmp_path: Path, suffix: str, image: bytes) -> None:
    '''Every TAP-derived layout round-trips the length, flag, data, and parity when representable.'''
    tap = FORMAT_REGISTRY.formats[_PREFIX + 'tap']
    derived = FORMAT_REGISTRY.formats[_PREFIX + suffix]
    path = tmp_path / 'source.tap'
    target = tmp_path / f'converted.{suffix}'
    restored = tmp_path / 'restored.tap'
    tap_bytes = b'\x03\0' + _TAPE_BLOCK
    path.write_bytes(tap_bytes)
    rom = tap(path)
    assert derived.convert(rom, target) is None
    assert target.read_bytes() == image
    rom = derived(target)
    assert tap.convert(rom, restored) is None
    assert restored.read_bytes() == tap_bytes


def test_mgt_img_conversion(tmp_path: Path) -> None:
    '''Alternating and sequential two-sided images preserve every track when reordered.'''
    mgt = FORMAT_REGISTRY.formats[_PREFIX + 'mgt']
    img = FORMAT_REGISTRY.formats[_PREFIX + 'img']
    path = tmp_path / 'source.mgt'
    target = tmp_path / 'converted.img'
    restored = tmp_path / 'restored.mgt'
    tracks = [bytes((index,)) * 5120 for index in range(160)]
    path.write_bytes(b''.join(tracks))
    rom = mgt(path)
    assert img.convert(rom, target) is None
    assert target.read_bytes() == b''.join(tracks[::2] + tracks[1::2])
    rom = img(target)
    assert mgt.convert(rom, restored) is None
    assert restored.read_bytes() == path.read_bytes()


@pytest.mark.parametrize(('extension', 'size', 'expected'), (
    ('.scr', 6912, FormatMatch.EXTENSION_MATCH),
    ('.scr', 6911, FormatMatch.INVALID),
    ('.scr', 6913, FormatMatch.INVALID),
    ('.bin', 6912, FormatMatch.NO_MATCH),
))
def test_scr_screen_dump(tmp_path: Path, extension: str, size: int, expected: FormatMatch) -> None:
    path = tmp_path / f'screen{extension}'
    path.write_bytes(bytes(size))
    fmt = FORMAT_REGISTRY.formats['sinclair-zx-spectrum-scr']
    assert FORMAT_REGISTRY.match(fmt, path) == expected
    if expected == FormatMatch.EXTENSION_MATCH:
        rom = fmt(path)
        assert rom['data'].read() == bytes(size)
        check_ids(rom, bytes(size), ra_data=bytes(size))
