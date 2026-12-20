# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Atari ST ROM formats.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.atari import ATARI_ST, ATARI_ST_CART, AtariSTCartRaw, AtariSTCartSTC, AtariSTGEMDOS, AtariSTTOS
from frit.core.rom.base import ROMMedia
from frit.core.types.format import FormatMatch, InvalidFormat
from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _make_raw_cart(magic: bytes = b'\xab\xcd\xef\x42', size: int = 0x1000) -> bytes:
    '''Build a synthetic Atari ST raw cartridge ROM image.'''
    assert size >= len(magic)
    return magic + bytes((i * 17) & 0xff for i in range(size - len(magic)))


def test_st_cart_raw_application(tmp_path: Path) -> None:
    '''Application cartridges (0xABCDEF42) are detected, read, and hashed.'''
    data = _make_raw_cart(b'\xab\xcd\xef\x42', 0x4000)
    path = tmp_path / 'app.rom'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST_CART.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH

    rom = AtariSTCartRaw(path)
    assert rom.media == ROMMedia.CARTRIDGE
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Application'
    check_ids(rom, data)


def test_st_cart_raw_diagnostic(tmp_path: Path) -> None:
    '''Diagnostic cartridges (0xFA52235F) are detected and report Diagnostic type.'''
    data = _make_raw_cart(b'\xfa\x52\x23\x5f', 0x20000)
    path = tmp_path / 'diag.img'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is FormatMatch.FULL_MATCH

    rom = AtariSTCartRaw(path)
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Diagnostic'
    check_ids(rom, data)


def test_st_cart_raw_min_size_and_structure_match(tmp_path: Path) -> None:
    '''Minimum size (40 bytes) matches; unknown extension yields STRUCTURE_MATCH.'''
    data = _make_raw_cart(b'\xab\xcd\xef\x42', 40)
    path = tmp_path / 'tiny.bin'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is FormatMatch.STRUCTURE_MATCH
    assert AtariSTCartRaw.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize(('data', 'expected'), (
    (_make_raw_cart(b'\xab\xcd\xef\x42', 39), FormatMatch.INVALID),
    (_make_raw_cart(b'\xab\xcd\xef\x42', 0x20001), FormatMatch.INVALID),
    (b'\x00\x00\x00\x00' + b'\x00' * 60, FormatMatch.BAD_STRUCTURE),
))
def test_st_cart_raw_rejects_invalid(tmp_path: Path, data: bytes, expected: FormatMatch) -> None:
    '''Cartridges with invalid size or magic are rejected.'''
    path = tmp_path / 'bad.rom'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is expected
    if expected is FormatMatch.BAD_STRUCTURE:
        with pytest.raises(InvalidFormat):
            AtariSTCartRaw(path)


def test_st_cart_stc_valid(tmp_path: Path) -> None:
    '''128 KiB STC cartridges with 4-byte prefix match and expose payload without header.'''
    payload = _make_raw_cart(b'\xab\xcd\xef\x42', 0x20000)
    data = b'\x00\x00\x00\x00' + payload
    path = tmp_path / 'app.stc'
    path.write_bytes(data)

    assert AtariSTCartSTC.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST_CART.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH

    rom = AtariSTCartSTC(path)
    assert rom.media == ROMMedia.CARTRIDGE
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Application'
    rom['data'].seek(0)
    assert rom['data'].read() == payload
    check_ids(rom, data)


def test_st_cart_stc_diagnostic(tmp_path: Path) -> None:
    '''Diagnostic STC cartridges report Diagnostic type.'''
    payload = _make_raw_cart(b'\xfa\x52\x23\x5f', 0x20000)
    data = b'\xde\xad\xbe\xef' + payload
    path = tmp_path / 'diag.stc'
    path.write_bytes(data)

    assert AtariSTCartSTC.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTCartSTC(path)
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Diagnostic'
    check_ids(rom, data)


@pytest.mark.parametrize(('data', 'expected'), (
    (b'\x00\x00\x00\x00' + _make_raw_cart(b'\xab\xcd\xef\x42', 0x10000), FormatMatch.INVALID),
    (b'\x00\x00\x00\x00' + _make_raw_cart(b'\xab\xcd\xef\x42', 0x20001), FormatMatch.INVALID),
    (b'\x00\x00\x00\x00' + b'\x00' * 0x20000, FormatMatch.BAD_STRUCTURE),
))
def test_st_cart_stc_rejects_invalid(tmp_path: Path, data: bytes, expected: FormatMatch) -> None:
    '''STC cartridges with wrong size or missing cartridge magic are rejected.'''
    path = tmp_path / 'bad.stc'
    path.write_bytes(data)

    assert AtariSTCartSTC.file_match(path) is expected
    if expected is FormatMatch.BAD_STRUCTURE:
        with pytest.raises(InvalidFormat):
            AtariSTCartSTC(path)


def test_st_cart_stc_to_raw_conversion(tmp_path: Path) -> None:
    '''STC cartridges convert losslessly to raw 128 KiB cartridge dumps.'''
    payload = _make_raw_cart(b'\xab\xcd\xef\x42', 0x20000)
    src = tmp_path / 'app.stc'
    src.write_bytes(b'\x12\x34\x56\x78' + payload)
    dst = tmp_path / 'app.rom'

    rom = AtariSTCartSTC(src)
    AtariSTCartRaw.convert(rom, dst)

    assert dst.read_bytes() == payload
    assert AtariSTCartRaw.file_match(dst) is FormatMatch.FULL_MATCH


def _make_tos(
    *,
    entry: int = 0x602e,
    version: int = 0x0104,
    base: int = 0x00fc_0000,
    date: int = 0x0406_1989,
    conf: int = 0x0001,
    ext: bytes = b'\x00\x00\x00\x00',
    size: int = 192 * 1024,
) -> bytes:
    '''Build a synthetic Atari ST TOS firmware ROM image.'''
    hdr = (
        entry.to_bytes(2, 'big')
        + version.to_bytes(2, 'big')
        + (base + 0x30).to_bytes(4, 'big')
        + base.to_bytes(4, 'big')
        + b'\x00\x01\x00\x00'
        + b'\x00\x00\x00\x00'
        + b'\x00\x00\x00\x00'
        + date.to_bytes(4, 'big')
        + conf.to_bytes(2, 'big')
        + b'\x12\x86'
        + b'\x00' * 12
        + ext
    )
    assert len(hdr) == 48
    return hdr + b'\x4e\x71' * ((size - 48) // 2)


def test_st_tos_valid_fc_and_e0(tmp_path: Path) -> None:
    '''Standard 192 KiB (0xFC0000) and 256 KiB EmuTOS (0xE00000) ROMs are parsed.'''
    data = _make_tos(version=0x0104, base=0x00fc_0000, date=0x0406_1989, conf=(1 << 1) | 1, size=192 * 1024)
    path = tmp_path / 'tos104de.img'
    path.write_bytes(data)

    assert AtariSTTOS.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTTOS(path)
    assert rom.media == ROMMedia.FIRMWARE
    hdr = rom.headers['Atari ST TOS Header']
    assert hdr['TOS Version'].value == '1.04'
    assert hdr['Base Address'].value == 0x00fc_0000
    assert hdr['Build Date'].value == '1989-04-06'
    assert hdr['Country'].value == 'Germany'
    assert hdr['Video Standard'].value == 'PAL'
    assert hdr['EmuTOS'].value is False
    check_ids(rom, data)

    emutos = _make_tos(version=0x0206, base=0x00e0_0000, date=0xabcd_ef01, conf=(99 << 1), ext=b'ETOS', size=256 * 1024)
    epath = tmp_path / 'etos256k.rom'
    epath.write_bytes(emutos)
    assert AtariSTTOS.file_match(epath) is FormatMatch.FULL_MATCH
    erom = AtariSTTOS(epath)
    ehdr = erom.headers['Atari ST TOS Header']
    assert ehdr['TOS Version'].value == '2.06'
    assert ehdr['Build Date'].value == '0xabcdef01'
    assert ehdr['Country'].value == 'Unknown (99)'
    assert ehdr['Video Standard'].value == 'NTSC'
    assert ehdr['EmuTOS'].value is True
    check_ids(erom, emutos)


def test_st_tos_000_boot_rom(tmp_path: Path) -> None:
    '''16 KiB TOS 0.00 early boot ROM is accepted and out-of-range BCD dates fall back to hex.'''
    data = _make_tos(version=0x0000, base=0x00fc_0000, date=0x9999_1989, size=16 * 1024)
    path = tmp_path / 'tos000.tos'
    path.write_bytes(data)
    assert AtariSTTOS.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTTOS(path)
    assert rom.headers['Atari ST TOS Header']['Build Date'].value == '0x99991989'


@pytest.mark.parametrize(('data', 'expected'), (
    (_make_tos(entry=0x601a), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_make_tos(version=0x0099), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_make_tos(version=0x0700), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_make_tos(base=0x00fc_0000, size=256 * 1024), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_make_tos(base=0x0010_0000), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'\x00' * 0x4000, FormatMatch.BAD_STRUCTURE),
    (_make_tos(size=0x4000)[:-1], FormatMatch.INVALID),
))
def test_st_tos_rejects_invalid(tmp_path: Path, data: bytes, expected: FormatMatch) -> None:
    '''Invalid TOS headers, entry points, versions, base addresses, and sizes are rejected.'''
    path = tmp_path / 'bad.tos'
    path.write_bytes(data)
    assert AtariSTTOS.file_match(path) is expected


def _make_gemdos(
    *,
    text: bytes = b'\x4e\x75',
    data: bytes = b'',
    bss: int = 0,
    sym: bytes = b'',
    flags: int = 0x0000_0007,
    absflag: int = 0,
    reloc: bytes = b'\x00\x00\x00\x00',
) -> bytes:
    '''Build a synthetic Atari ST GEMDOS executable.'''
    hdr = (
        b'\x60\x1a'
        + len(text).to_bytes(4, 'big')
        + len(data).to_bytes(4, 'big')
        + bss.to_bytes(4, 'big')
        + len(sym).to_bytes(4, 'big')
        + b'\x00\x00\x00\x00'
        + flags.to_bytes(4, 'big')
        + absflag.to_bytes(2, 'big')
    )
    assert len(hdr) == 28
    return hdr + text + data + sym + reloc


@pytest.mark.parametrize('ext', ('.prg', '.tos', '.ttp', '.app'))
def test_st_gemdos_valid(tmp_path: Path, ext: str) -> None:
    '''Valid GEMDOS executables match across all extensions and expose PH header metadata.'''
    blob = _make_gemdos(text=b'\x4e\x71' * 16, data=b'HELLO\x00', bss=256, sym=b'\x00' * 14, flags=0x07, absflag=0)
    path = tmp_path / f'demo{ext}'
    path.write_bytes(blob)

    assert AtariSTGEMDOS.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH

    rom = AtariSTGEMDOS(path)
    assert rom.media == ROMMedia.DIGITAL_FILE
    hdr = rom.headers['Atari ST GEMDOS Header']
    assert hdr['Text Size'].value == 32
    assert hdr['Data Size'].value == 6
    assert hdr['BSS Size'].value == 256
    assert hdr['Symbol Table Size'].value == 14
    assert hdr['Program Flags'].value == 0x07
    assert hdr['Relocatable'].value is True
    assert hdr['Payload Size'].value == 28 + 32 + 6 + 14
    check_ids(rom, blob)


def test_st_gemdos_non_relocatable_minimal(tmp_path: Path) -> None:
    '''Minimal 28-byte non-relocatable GEMDOS header without trailing bytes is accepted.'''
    blob = _make_gemdos(text=b'', data=b'', absflag=1, reloc=b'')
    path = tmp_path / 'empty.prg'
    path.write_bytes(blob)

    assert AtariSTGEMDOS.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTGEMDOS(path)
    assert rom.headers['Atari ST GEMDOS Header']['Relocatable'].value is False


@pytest.mark.parametrize(('blob', 'expected'), (
    (_make_gemdos(text=b'\x00' * 100, reloc=b'')[:-10], FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'\x60\x1a' + b'\x00' * 26 + b'JAGR' + b'\x00' * 16, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'\x60\x1b' + b'\x00' * 40, FormatMatch.BAD_STRUCTURE),
    (b'\x60\x1a' + b'\x00' * 10, FormatMatch.INVALID),
))
def test_st_gemdos_rejects_invalid(tmp_path: Path, blob: bytes, expected: FormatMatch) -> None:
    '''Truncated GEMDOS files, Jaguar Server JAGR files, wrong magic, and short files are rejected.'''
    path = tmp_path / 'bad.prg'
    path.write_bytes(blob)
    assert AtariSTGEMDOS.file_match(path) is expected
