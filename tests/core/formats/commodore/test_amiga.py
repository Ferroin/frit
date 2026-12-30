# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Commodore Amiga Hunk executable format.'''

from typing import TYPE_CHECKING
lazy import struct

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.commodore.amiga import AmigaHunkExecutable
from frit.core.formats.platform import Platform
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _build_hunk() -> bytes:
    return struct.pack(
        '>IIIIIIII',
        0x0000_03f3,  # HUNK_HEADER
        0,            # No resident libraries
        2,            # Table size
        0,            # First hunk
        1,            # Last hunk
        0x4000_0004,  # Hunk 0: 16 bytes, Chip RAM
        0x8000_0002,  # Hunk 1: 8 bytes, Fast RAM
        0x0000_03e9,  # HUNK_CODE
    ) + bytes(16)


def test_amiga_hunk_detection_and_metadata(tmp_path: Path) -> None:
    path = tmp_path / 'demo.hunk'
    path.write_bytes(_build_hunk())

    assert FORMAT_REGISTRY.detect_format(path) == [(AmigaHunkExecutable, FormatMatch.FULL_MATCH)]
    rom = AmigaHunkExecutable(path)
    check_ids(rom, path.read_bytes())
    assert rom.META.platform is Platform.COMMODORE_AMIGA
    header = rom.headers['Amiga Hunk header']
    assert header['Resident Libraries'].value == ()
    assert header['Table Size'].value == 2
    hunks = header['Hunks'].value
    assert isinstance(hunks, tuple)
    assert len(hunks) == 2


def test_amiga_hunk_invalid_block_type(tmp_path: Path) -> None:
    bad = tmp_path / 'bad.hunk'
    bad.write_bytes(struct.pack('>IIIIIII', 0x0000_03f3, 0, 1, 0, 0, 4, 0x0000_9999))
    assert AmigaHunkExecutable.file_match(bad) is FormatMatch.BAD_STRUCTURE
