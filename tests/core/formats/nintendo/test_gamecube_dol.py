# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Nintendo GameCube / Wii DOL executables.'''

from typing import TYPE_CHECKING
lazy from struct import pack

from frit.core.formats.nintendo.gamecube import GameCubeDOL
from frit.core.rom.helpers.executable.dol import GameCubeDOLHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def _build_dol(*, entry: int = 0x8000_3100, text_size: int = 0x100, payload: bytes | None = None) -> bytes:
    offsets = [0x100] + [0] * 17
    addrs = [0x8000_3100] + [0] * 17
    sizes = [text_size] + [0] * 17
    header = pack('>57I28s', *offsets, *addrs, *sizes, 0x8001_0000, 0x200, entry, bytes(28))
    return header + (bytes(text_size) if payload is None else payload)


def test_gamecube_dol(tmp_path: Path) -> None:
    data = _build_dol()
    path = tmp_path / 'boot.dol'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(GameCubeDOL, FormatMatch.FULL_MATCH)]
    rom = GameCubeDOL(path)
    check_ids(rom, data)
    header = rom.headers[GameCubeDOLHeader.META.name]
    assert header['Entry Point'].value == 0x8000_3100
    assert header['BSS Address'].value == 0x8001_0000
    assert header['BSS Size'].value == 0x200
    assert header['Section Count'].value == 1
    assert rom['data'].read() == data


def test_gamecube_dol_rejects_bad_entry_and_truncation(tmp_path: Path) -> None:
    bad_entry = tmp_path / 'bad_entry.dol'
    bad_entry.write_bytes(_build_dol(entry=0x8000_5000))
    assert GameCubeDOL.file_match(bad_entry) == FormatMatch.BAD_STRUCTURE

    short = tmp_path / 'short.dol'
    short.write_bytes(_build_dol(payload=b'\x00' * 0x20))
    assert GameCubeDOL.file_match(short) == FormatMatch.BAD_STRUCTURE

    # Non-zero padding
    bad_pad = bytearray(_build_dol())
    bad_pad[228] = 1
    p_pad = tmp_path / 'bad_pad.dol'
    p_pad.write_bytes(bytes(bad_pad))
    assert GameCubeDOL.file_match(p_pad) is FormatMatch.BAD_STRUCTURE

    # Unaligned entry point
    p_align = tmp_path / 'unaligned.dol'
    p_align.write_bytes(_build_dol(entry=0x8000_3101))
    assert GameCubeDOL.file_match(p_align) is FormatMatch.BAD_STRUCTURE

    # Section load address outside GameCube/Wii RAM
    bad_ram = bytearray(_build_dol())
    bad_ram[18 * 4:19 * 4] = pack('>I', 0x0001_0000)
    p_ram = tmp_path / 'bad_ram.dol'
    p_ram.write_bytes(bytes(bad_ram))
    assert GameCubeDOL.file_match(p_ram) is FormatMatch.BAD_STRUCTURE
