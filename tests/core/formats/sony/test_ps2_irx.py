# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Sony PlayStation 2 IRX IOP modules.'''

from typing import TYPE_CHECKING
lazy from struct import pack

import pytest

from frit.core.formats.sony.ps2 import PlayStation2IRX, PlayStation2IRXHeader, RAPlayStation2Hash
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def _build_irx(*, elf_type: int = 0xff80, module_name: bytes = b'sio2man\0', module_version: int = 0x0102) -> bytes:
    iopmod = pack('<6IH', 0xffff_ffff, 0x0000_0000, 0, 0x100, 0, 0, module_version) + module_name
    ph_offset = 0x34
    iopmod_offset = ph_offset + 0x20
    ehdr = pack(
        '<16sHHIIIIIHHHHHH',
        b'\x7fELF\x01\x01\x01' + bytes(9),
        elf_type,
        8,  # EM_MIPS
        1,
        0,
        ph_offset,
        0,
        0,
        0x34,
        0x20,
        1,
        0,
        0,
        0,
    )
    phdr = pack('<8I', 0x7000_0080, iopmod_offset, 0, 0, len(iopmod), len(iopmod), 0, 4)
    return ehdr + phdr + iopmod


def test_ps2_irx(tmp_path: Path) -> None:
    data = _build_irx()
    path = tmp_path / 'sio2man.irx'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(PlayStation2IRX, FormatMatch.FULL_MATCH)]
    rom = PlayStation2IRX(path)
    check_ids(rom, data)
    header = rom.headers[PlayStation2IRXHeader.META.name]
    assert header['Module Name'].value == 'sio2man'
    assert header['Module Version'].value == 0x0102
    assert rom['data'].read() == data


def test_ps2_irx_rejects_non_iop_elf_type(tmp_path: Path) -> None:
    path = tmp_path / 'bad.irx'
    path.write_bytes(_build_irx(elf_type=2))
    assert PlayStation2IRX.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_ps2_irx_edge_cases(tmp_path: Path) -> None:
    # Entry Point + RAPlayStation2Hash TypeError
    ok_path = tmp_path / 'ok.irx'
    ok_path.write_bytes(_build_irx())
    rom = PlayStation2IRX(ok_path)
    assert rom.headers[PlayStation2IRXHeader.META.name]['Entry Point'].value == 0
    with pytest.raises(TypeError, match='can only hash PlayStation 2 disc images'):
        RAPlayStation2Hash().update(rom)

    # Invalid ELF bytes after magic
    bad_elf = tmp_path / 'bad_elf.irx'
    bad_elf.write_bytes(b'\x7fELF' + b'\0' * 48)
    assert PlayStation2IRX.file_match(bad_elf) is FormatMatch.BAD_STRUCTURE

    # Wrong machine (EM_386 = 3 instead of EM_MIPS = 8)
    wrong_mach = bytearray(_build_irx())
    wrong_mach[18:20] = pack('<H', 3)
    wrong_mach_path = tmp_path / 'wrong_mach.irx'
    wrong_mach_path.write_bytes(bytes(wrong_mach))
    assert PlayStation2IRX.file_match(wrong_mach_path) is FormatMatch.BAD_STRUCTURE

    # No IOPMOD segment (change segment type to PT_NULL)
    no_iopmod = bytearray(_build_irx())
    no_iopmod[0x34:0x38] = pack('<I', 0)
    no_iopmod_path = tmp_path / 'no_iopmod.irx'
    no_iopmod_path.write_bytes(bytes(no_iopmod))
    rom_no = PlayStation2IRX(no_iopmod_path)
    assert rom_no.headers[PlayStation2IRXHeader.META.name]['Module Name'].value == ''

    # IOPMOD segment pointing past EOF (len(raw) < _IOPMOD_STRUCT.size)
    trunc_iopmod = bytearray(_build_irx())
    trunc_iopmod[0x34 + 4:0x34 + 8] = pack('<I', 0x1000)
    trunc_iopmod_path = tmp_path / 'trunc_iopmod.irx'
    trunc_iopmod_path.write_bytes(bytes(trunc_iopmod))
    rom_trunc = PlayStation2IRX(trunc_iopmod_path)
    assert rom_trunc.headers[PlayStation2IRXHeader.META.name]['Module Name'].value == ''
