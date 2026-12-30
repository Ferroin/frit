# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the generic COFF/ECOFF/XCOFF executable fallback format.'''

from typing import TYPE_CHECKING
lazy import struct

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.atari.jaguar import AtariJaguarCOFF
from frit.core.formats.fallback.coff import GenericCOFF
from frit.core.formats.platform import Platform
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _i386_coff() -> bytes:
    opt = struct.pack('<HHIIIIII', 0x010b, 1, 0x10, 0x04, 0x08, 0x1000, 0x1000, 0x2000)
    hdr = struct.pack('<HHIIIHH', 0x014c, 1, 0x60000000, 0, 0, len(opt), 0x0002)
    scn_end = len(hdr) + len(opt) + 40
    scn = struct.pack('<8sIIIIIIHHI', b'.text\x00\x00\x00', 0x1000, 0x1000, 4, scn_end, 0, 0, 0, 0, 0x0020)
    return hdr + opt + scn + b'\x90\x90\x90\x90'


def _jaguar_coff() -> bytes:
    # Atari Jaguar COFF: big-endian 0x0150 header + 28-byte optional header + payload
    hdr = struct.pack('>HHIIIHH', 0x0150, 0, 0, 0, 0, 28, 0x0002)
    opt = struct.pack('>HHIIIIII', 0x0107, 0, 4, 0, 0, 0x4000, 0x4000, 0x4004)
    return hdr + opt + bytes(120) + b'\x4e\x71\x4e\x71'


def test_generic_coff_detection_and_metadata(tmp_path: Path) -> None:
    path = tmp_path / 'sample.coff'
    path.write_bytes(_i386_coff())

    assert FORMAT_REGISTRY.detect_format(path) == [(GenericCOFF, FormatMatch.FULL_MATCH)]
    rom = GenericCOFF(path)
    check_ids(rom, path.read_bytes())
    assert rom.META.platform is Platform.UNKNOWN
    assert rom.META.fallback is True
    header = rom.headers['COFF header']
    assert header['Variant'].value == 'COFF'
    assert header['Bits'].value == 32
    assert header['Byte Order'].value == 'little'
    assert header['Machine'].value == 'I386'
    assert header['Flags'].value == 0x0002
    assert header['Entry Point'].value == 0x1000
    sections = header['Sections'].value
    assert isinstance(sections, tuple)
    assert len(sections) == 1


def test_jaguar_coff_takes_precedence_over_generic(tmp_path: Path) -> None:
    path = tmp_path / 'game.cof'
    path.write_bytes(_jaguar_coff())

    assert FORMAT_REGISTRY.detect_format(path) == [(AtariJaguarCOFF, FormatMatch.FULL_MATCH)]


def test_generic_coff_invalid_structure(tmp_path: Path) -> None:
    bad = tmp_path / 'bad.coff'
    # Valid COFF magic (0x014c) but section count exceeds file size
    bad.write_bytes(struct.pack('<HHIIIHH', 0x014c, 10, 0, 0, 0, 0, 0))

    assert GenericCOFF.file_match(bad) is FormatMatch.BAD_STRUCTURE
