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
