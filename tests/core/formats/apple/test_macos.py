# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Apple Mac OS PEF executable format.'''

from typing import TYPE_CHECKING
lazy import struct

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.apple.macos import MacOSPEFExecutable
from frit.core.formats.platform import Platform
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _build_pef(*, arch: bytes = b'pwpc') -> bytes:
    hdr = struct.pack('>8s4sIIIIIHHI', b'Joy!peff', arch, 1, 0x1234_5678, 0, 0, 1, 1, 1, 0)
    scn_end = len(hdr) + 28
    scn = struct.pack('>iIIIIIBBBB', -1, 0, 4, 4, 4, scn_end, 0, 4, 1, 0)
    return hdr + scn + b'\x60\x00\x00\x00'


def test_macos_pef_detection_and_metadata(tmp_path: Path) -> None:
    path = tmp_path / 'app.pef'
    path.write_bytes(_build_pef())

    assert FORMAT_REGISTRY.detect_format(path) == [(MacOSPEFExecutable, FormatMatch.FULL_MATCH)]
    rom = MacOSPEFExecutable(path)
    check_ids(rom, path.read_bytes())
    assert rom.META.platform is Platform.APPLE_MACOS
    header = rom.headers['Mac OS PEF header']
    assert header['Architecture'].value == 'PowerPC'
    assert header['Format Version'].value == 1
    assert header['Timestamp'].value == 0x1234_5678
    sections = header['Sections'].value
    assert isinstance(sections, tuple)
    assert len(sections) == 1


def test_macos_pef_invalid_architecture(tmp_path: Path) -> None:
    bad = tmp_path / 'bad.pef'
    bad.write_bytes(_build_pef(arch=b'xxxx'))
    assert MacOSPEFExecutable.file_match(bad) is FormatMatch.BAD_STRUCTURE
