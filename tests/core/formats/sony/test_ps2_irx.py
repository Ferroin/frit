# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Sony PlayStation 2 IRX IOP modules.'''

from typing import TYPE_CHECKING
lazy from struct import pack

from frit.core.formats.sony.ps2 import PlayStation2IRX, PlayStation2IRXHeader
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
