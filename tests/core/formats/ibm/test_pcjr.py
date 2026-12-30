# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for JrRipCart cartridge dumps.'''

from typing import TYPE_CHECKING

from frit.core.formats.ibm.pcjr import PCjrCartridge
from frit.core.types.format import FormatMatch
lazy from tests.helpers import canonical_files
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def test_jrc_payload_and_load_segment(tmp_path: Path) -> None:
    header = bytearray(0x200)
    header[:4] = b'PCjr'
    header[0x1ce:0x1d0] = b'\x00\xd0'
    payload = b'\x55\xaa\x01' + bytes(509)
    path = tmp_path / 'program.jrc'
    path.write_bytes(header + payload)
    assert PCjrCartridge.file_match(path) is FormatMatch.FULL_MATCH
    assert PCjrCartridge.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    rom = PCjrCartridge(path)
    assert rom.headers['JrRipCart header']['Load Segment'].value == 0xd000
    assert rom['data'].read() == payload
    assert canonical_files(rom) == {'.bin': payload}


def test_jrc_bad_signature_and_truncated_payload(tmp_path: Path) -> None:
    path = tmp_path / 'bad.jrc'
    path.write_bytes(bytes(0x201))
    assert PCjrCartridge.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert PCjrCartridge.file_match(path, ignore_extensions=True) is FormatMatch.NO_MATCH

    path = tmp_path / 'empty.jrc'
    path.write_bytes(b'PCjr' + bytes(508))
    assert PCjrCartridge.file_match(path) is FormatMatch.INVALID


def test_libretro_id(tmp_path: Path) -> None:
    '''The libretro ID MUST be the CRC32 of the file, as RetroArch does not list `.jrc` in extension_to_file_type().'''
    data = b'PCjr' + bytes(range(254)) * 2 + b'\x55\xaa\x01' + bytes(509)
    path = tmp_path / 'program.jrc'
    path.write_bytes(data)
    rom = PCjrCartridge(path)
    # The header is part of the file that RetroArch reads.
    assert rom['data'].size == len(data) - 0x200
    check_ids(rom, data)
