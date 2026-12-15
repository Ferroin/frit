# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Sony PlayStation Portable ELF executables and PRX modules.'''

from typing import TYPE_CHECKING
lazy from struct import pack

from frit.core.formats.sony.psp import PSPELF, PSPPRX, PSPELFHeader, PSPPRXHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def _build_psp_elf(*, elf_type: int = 2, flags: int = 0x00a2_0000, vaddr: int = 0x0880_4000, name: bytes = b'MyPSPApp') -> bytes:
    ph_offset = 0x34
    data_offset = ph_offset + 0x20
    modinfo = pack('<HBB28s5I', 0x0000, 1, 2, name.ljust(28, b'\0'), 0, 0, 0, 0, 0)
    ehdr = pack(
        '<16sHHIIIIIHHHHHH',
        b'\x7fELF\x01\x01\x01' + bytes(9),
        elf_type,
        8,  # EM_MIPS
        1,
        vaddr,
        ph_offset,
        0,
        flags,
        0x34,
        0x20,
        1,
        0,
        0,
        0,
    )
    phdr = pack('<8I', 1, data_offset, vaddr, data_offset, len(modinfo), len(modinfo), 5, 4)
    return ehdr + phdr + modinfo


def _build_encrypted_prx(name: bytes = b'sceSampleMod') -> bytes:
    header = bytearray(0x150)
    header[0:4] = b'~PSP'
    header[6] = 3
    header[7] = 1
    header[0x0a:0x0a + len(name)] = name
    return bytes(header) + b'\xaa' * 16


def test_psp_elf(tmp_path: Path) -> None:
    data = _build_psp_elf()
    path = tmp_path / 'homebrew.elf'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(PSPELF, FormatMatch.FULL_MATCH)]
    rom = PSPELF(path)
    check_ids(rom, data)
    header = rom.headers[PSPELFHeader.META.name]
    assert header['Entry Point'].value == 0x0880_4000
    assert header['Module Name'].value == 'MyPSPApp'
    assert header['Module Version'].value == (2, 1)
    assert rom['data'].read() == data


def test_psp_elf_rejects_non_allegrex(tmp_path: Path) -> None:
    path = tmp_path / 'bad.elf'
    path.write_bytes(_build_psp_elf(flags=0))
    assert PSPELF.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_psp_prx_elf_and_encrypted(tmp_path: Path) -> None:
    plain_data = _build_psp_elf(elf_type=0xffa0, name=b'plainmod')
    plain_path = tmp_path / 'plain.prx'
    plain_path.write_bytes(plain_data)
    assert FORMAT_REGISTRY.detect_format(plain_path) == [(PSPPRX, FormatMatch.FULL_MATCH)]
    plain_rom = PSPPRX(plain_path)
    check_ids(plain_rom, plain_data)
    plain_hdr = plain_rom.headers[PSPPRXHeader.META.name]
    assert plain_hdr['Encrypted'].value is False
    assert plain_hdr['Module Name'].value == 'plainmod'

    enc_data = _build_encrypted_prx()
    enc_path = tmp_path / 'enc.prx'
    enc_path.write_bytes(enc_data)
    assert FORMAT_REGISTRY.detect_format(enc_path) == [(PSPPRX, FormatMatch.FULL_MATCH)]
    enc_rom = PSPPRX(enc_path)
    check_ids(enc_rom, enc_data)
    enc_hdr = enc_rom.headers[PSPPRXHeader.META.name]
    assert enc_hdr['Encrypted'].value is True
    assert enc_hdr['Module Name'].value == 'sceSampleMod'
    assert enc_hdr['Module Version'].value == (1, 3)


def test_psp_elf_edge_cases(tmp_path: Path) -> None:
    # Invalid ELF bytes after magic -> InvalidELF caught as BadHeader
    bad_elf = tmp_path / 'bad_elf.elf'
    bad_elf.write_bytes(b'\x7fELF' + b'\x00' * 48)
    assert PSPELF.file_match(bad_elf) is FormatMatch.BAD_STRUCTURE

    # Load segment outside PSP RAM
    bad_ram = tmp_path / 'bad_ram.elf'
    bad_ram.write_bytes(_build_psp_elf(vaddr=0x0001_0000))
    assert PSPELF.file_match(bad_ram) is FormatMatch.BAD_STRUCTURE

    # Load segment with physical_address == 0 (no modinfo)
    no_modinfo_data = bytearray(_build_psp_elf())
    no_modinfo_data[0x34 + 12:0x34 + 16] = pack('<I', 0)
    no_modinfo = tmp_path / 'no_modinfo.elf'
    no_modinfo.write_bytes(bytes(no_modinfo_data))
    rom = PSPELF(no_modinfo)
    hdr = rom.headers[PSPELFHeader.META.name]
    assert hdr['Module Name'].value == ''
    assert hdr['Module Version'].value is None

    # Load segment with modinfo_offset pointing past EOF (_read_sce_module_info returns None)
    eof_modinfo_data = bytearray(_build_psp_elf())
    eof_modinfo_data[0x34 + 12:0x34 + 16] = pack('<I', 0x1000)
    eof_modinfo = tmp_path / 'eof_modinfo.elf'
    eof_modinfo.write_bytes(bytes(eof_modinfo_data))
    rom2 = PSPELF(eof_modinfo)
    hdr2 = rom2.headers[PSPELFHeader.META.name]
    assert hdr2['Module Name'].value == ''
    assert hdr2['Module Version'].value is None


def test_psp_prx_edge_cases(tmp_path: Path) -> None:
    # Truncated ~PSP header
    trunc = tmp_path / 'trunc.prx'
    trunc.write_bytes(b'~PSP' + b'\x00' * 16)
    assert PSPPRX.file_match(trunc) is FormatMatch.BAD_STRUCTURE

    # Invalid ELF bytes after magic
    bad_elf = tmp_path / 'bad_elf.prx'
    bad_elf.write_bytes(b'\x7fELF' + b'\x00' * 48)
    assert PSPPRX.file_match(bad_elf) is FormatMatch.BAD_STRUCTURE

    # PRX ELF with 0 PT_LOAD segments
    no_load = bytearray(_build_psp_elf(elf_type=0xffa0))
    no_load[0x34:0x38] = pack('<I', 0)  # PT_NULL
    no_load_path = tmp_path / 'no_load.prx'
    no_load_path.write_bytes(bytes(no_load))
    rom0 = PSPPRX(no_load_path)
    assert rom0.headers[PSPPRXHeader.META.name]['Module Name'].value == ''

    # PRX ELF with physical_address == 0
    no_modinfo = bytearray(_build_psp_elf(elf_type=0xffa0))
    no_modinfo[0x34 + 12:0x34 + 16] = pack('<I', 0)
    no_modinfo_path = tmp_path / 'no_modinfo.prx'
    no_modinfo_path.write_bytes(bytes(no_modinfo))
    rom1 = PSPPRX(no_modinfo_path)
    assert rom1.headers[PSPPRXHeader.META.name]['Module Name'].value == ''

    # PRX ELF with modinfo_offset past EOF
    eof_modinfo = bytearray(_build_psp_elf(elf_type=0xffa0))
    eof_modinfo[0x34 + 12:0x34 + 16] = pack('<I', 0x1000)
    eof_modinfo_path = tmp_path / 'eof_modinfo.prx'
    eof_modinfo_path.write_bytes(bytes(eof_modinfo))
    rom2 = PSPPRX(eof_modinfo_path)
    assert rom2.headers[PSPPRXHeader.META.name]['Module Name'].value == ''
