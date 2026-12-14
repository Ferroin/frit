# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Sony PlayStation PS-X EXE executables.'''

from typing import TYPE_CHECKING
lazy from struct import pack

from frit.core.formats.sony.ps1 import PlayStationEXE, PlayStationEXEHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def _build_psexe(
    *,
    pc: int = 0x8001_0000,
    gp: int = 0,
    dest: int = 0x8001_0000,
    payload: bytes = b'\x00' * 0x800,
    declared_size: int | None = None,
    marker: bytes = b'Sony Computer Entertainment Inc. for North America area',
) -> bytes:
    size = len(payload) if declared_size is None else declared_size
    header = bytearray(0x800)
    header[0:8] = b'PS-X EXE'
    header[0x10:0x38] = pack('<10I', pc, gp, dest, size, 0, 0, 0, 0, 0x801f_fff0, 0)
    header[0x4c:0x4c + len(marker)] = marker
    return bytes(header) + payload


def test_ps1_exe(tmp_path: Path) -> None:
    data = _build_psexe()
    path = tmp_path / 'demo.psexe'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(PlayStationEXE, FormatMatch.FULL_MATCH)]
    rom = PlayStationEXE(path)
    check_ids(rom, data)
    header = rom.headers[PlayStationEXEHeader.META.name]
    assert header['Initial PC'].value == 0x8001_0000
    assert header['Destination Address'].value == 0x8001_0000
    assert header['File Size'].value == 0x800
    assert header['Initial SP Base'].value == 0x801f_fff0
    assert header['Marker'].value == 'Sony Computer Entertainment Inc. for North America area'
    assert rom['data'].read() == data


def test_ps1_exe_rejects_truncated_payload(tmp_path: Path) -> None:
    path = tmp_path / 'short.exe'
    path.write_bytes(_build_psexe(payload=b'\x00' * 0x100, declared_size=0x800))
    assert PlayStationEXE.file_match(path) == FormatMatch.BAD_STRUCTURE
