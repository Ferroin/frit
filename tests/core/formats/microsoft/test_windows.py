# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Microsoft Windows NE, LE, LX, PE, and PE32+ executable formats.'''

import struct

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.microsoft.dos import DOSMZExecutable
from frit.core.formats.microsoft.windows import (
    WindowsLEExecutable,
    WindowsLXExecutable,
    WindowsNEExecutable,
    WindowsPE32PlusExecutable,
    WindowsPEExecutable,
)
from frit.core.formats.platform import Platform
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.base import ROM


def _mz_stub(lfanew: int = 0x40) -> bytes:
    hdr = struct.pack('<2s13H', b'MZ', 0x40, 1, 0, 4, 0, 0xffff, 0, 0, 0, 0, 0, 0x40, 0)
    return hdr + bytes(0x3c - len(hdr)) + struct.pack('<I', lfanew) + bytes(lfanew - 0x40)


def _build_ne() -> bytes:
    ne = struct.pack(
        '<2sBBHHIBBHHHHHHIIIHHHHHHBBHH',
        b'NE', 5, 10, 0, 0, 0, 0x02, 0x03, 0, 0, 0, 0, 0, 0, (0x0001 << 16) | 0x0100, 0, 2,
        0, 0, 0, 0, 0, 0, 2, 0, 0, 0,
    )
    return _mz_stub() + ne + bytes(16)


def _build_le_lx(sig: bytes) -> bytes:
    hdr = struct.pack(
        '<2sBBHIIHIIIIIIIIIIII',
        sig, 0, 0, 2, 0, 2, 1, 0, 4, 1, 0x1000, 2, 0x2000, 0x1000, 0, 0, 0, 0, 0,
    )
    return _mz_stub() + hdr + bytes(16)


def _build_pe(*, pe32_plus: bool = False) -> bytes:
    machine = 0x8664 if pe32_plus else 0x014c
    opt_size = 0x70 if pe32_plus else 0x60
    coff = struct.pack('<HHIIIHH', machine, 1, 0x60000000, 0, 0, opt_size, 0x0002)
    if pe32_plus:
        opt_prefix = struct.pack('<HBBIIIIIQ', 0x020b, 14, 0, 0x10, 0, 0, 0x1000, 0x1000, 0x1_4000_0000)
    else:
        opt_prefix = struct.pack('<HBBIIIIIII', 0x010b, 14, 0, 0x10, 0, 0, 0x1000, 0x1000, 0x2000, 0x0040_0000)
    opt = bytearray(opt_size)
    opt[:len(opt_prefix)] = opt_prefix
    struct.pack_into('<H', opt, 0x44, 3)  # Windows CUI
    scn_end = 0x40 + 4 + len(coff) + opt_size + 40
    scn = struct.pack('<8sIIIIIIHHI', b'.text\x00\x00\x00', 4, 0x1000, 4, scn_end, 0, 0, 0, 0, 0x60000020)
    return _mz_stub() + b'PE\x00\x00' + coff + bytes(opt) + scn + b'\x90\x90\x90\x90'


def test_windows_ne(tmp_path: Path) -> None:
    path = tmp_path / 'win16.exe'
    path.write_bytes(_build_ne())

    assert FORMAT_REGISTRY.detect_format(path) == [(WindowsNEExecutable, FormatMatch.FULL_MATCH)]
    assert DOSMZExecutable.file_match(path) is FormatMatch.BAD_STRUCTURE
    rom = WindowsNEExecutable(path)
    assert rom.META.platform is Platform.MICROSOFT_WINDOWS
    header = rom.headers['Windows NE header']
    assert header['Linker Version'].value == '5.10'
    assert header['Target OS'].value == 'Windows'
    assert header['Segment Count'].value == 2
    assert header['Entry Point'].value == '0001:0100'


def test_windows_le_and_lx(tmp_path: Path) -> None:
    for sig, cls, hdr_name in (
        (b'LE', WindowsLEExecutable, 'Windows LE header'),
        (b'LX', WindowsLXExecutable, 'Windows LX header'),
    ):
        path = tmp_path / f'prog_{sig.decode()}.exe'
        path.write_bytes(_build_le_lx(sig))
        assert FORMAT_REGISTRY.detect_format(path) == [(cls, FormatMatch.FULL_MATCH)]
        assert DOSMZExecutable.file_match(path) is FormatMatch.BAD_STRUCTURE
        header = cls(path).headers[hdr_name]
        assert header['CPU'].value == '386'
        assert header['Target OS'].value == 'Windows'
        assert header['Page Count'].value == 4
        assert header['Page Size'].value == 0x1000
        assert header['Entry Point'].value == 0x1000


def test_windows_pe_and_pe32_plus(tmp_path: Path) -> None:
    pe32 = tmp_path / 'app32.exe'
    pe32.write_bytes(_build_pe(pe32_plus=False))
    assert FORMAT_REGISTRY.detect_format(pe32) == [(WindowsPEExecutable, FormatMatch.FULL_MATCH)]
    assert DOSMZExecutable.file_match(pe32) is FormatMatch.BAD_STRUCTURE
    h32 = WindowsPEExecutable(pe32).headers['Windows PE header']
    assert h32['Machine'].value == 'I386'
    assert h32['Subsystem'].value == 'Windows CUI'
    assert h32['Entry Point'].value == 0x1000
    assert h32['Image Base'].value == 0x0040_0000
    sections32 = h32['Sections'].value
    assert isinstance(sections32, tuple)
    assert len(sections32) == 1

    pe64 = tmp_path / 'app64.exe'
    pe64.write_bytes(_build_pe(pe32_plus=True))
    assert FORMAT_REGISTRY.detect_format(pe64) == [(WindowsPE32PlusExecutable, FormatMatch.FULL_MATCH)]
    assert DOSMZExecutable.file_match(pe64) is FormatMatch.BAD_STRUCTURE
    h64 = WindowsPE32PlusExecutable(pe64).headers['Windows PE32+ header']
    assert h64['Machine'].value == 'AMD64'
    assert h64['Image Base'].value == 0x1_4000_0000


@pytest.mark.parametrize(('name', 'format_class', 'data'), (
    ('win16.exe', WindowsNEExecutable, _build_ne()),
    ('driver.vxd', WindowsLEExecutable, _build_le_lx(b'LE')),
    ('library.dll', WindowsLXExecutable, _build_le_lx(b'LX')),
    ('app32.exe', WindowsPEExecutable, _build_pe()),
    ('app64.exe', WindowsPE32PlusExecutable, _build_pe(pe32_plus=True)),
))
def test_libretro_id(name: str, format_class: type[ROM], data: bytes, tmp_path: Path) -> None:
    '''The libretro ID MUST be the CRC32 of the file, as RetroArch does not list the extensions of executables in extension_to_file_type().'''
    path = tmp_path / name
    path.write_bytes(data)
    check_ids(format_class(path), data)
