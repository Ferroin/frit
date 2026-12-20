# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for IBM PC disk formats.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY
from frit.core.formats.ibm.pc import RawHardDisk
from frit.core.rom.header.exceptions import BadHeader
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path


def _raw_disk(*, status: int = 0x80, first: int = 1, count: int = 3) -> bytes:
    disk = bytearray(4 * 512)
    disk[0x1be] = status
    disk[0x1c2] = 0x06
    disk[0x1c6:0x1ca] = first.to_bytes(4, 'little')
    disk[0x1ca:0x1ce] = count.to_bytes(4, 'little')
    disk[0x1fe:0x200] = b'\x55\xaa'
    disk[-4:] = b'TEST'
    return bytes(disk)


def test_raw_hard_disk_detection_and_bytes(tmp_path: Path) -> None:
    path = tmp_path / 'hard-disk.img'
    data = _raw_disk()
    path.write_bytes(data)
    assert (RawHardDisk, FormatMatch.HEURISTIC_MATCH) in REGISTRY.detect_format(path)
    assert RawHardDisk.file_match(path, ignore_extensions=True) is FormatMatch.NO_MATCH
    rom = RawHardDisk(path)
    assert rom['disk'].read() == data
    assert rom.info['partitions'] == (frozendict(type=6, offset=512, size=1536),)


def test_raw_hard_disk_requires_partition_evidence_for_detection(tmp_path: Path) -> None:
    for name, data in (
        ('blank', bytes(512)),
        ('bad-status', _raw_disk(status=1)),
        ('invalid-first-sector', _raw_disk(first=0)),
        ('empty-partition', _raw_disk(count=0)),
        ('outside-image', _raw_disk(count=4)),
    ):
        path = tmp_path / f'{name}.raw'
        path.write_bytes(data)
        assert RawHardDisk.file_match(path) is FormatMatch.NO_MATCH
        assert RawHardDisk(path)['disk'].read() == data

    malformed = tmp_path / 'misaligned.raw'
    malformed.write_bytes(bytes(513))
    assert RawHardDisk.file_match(malformed) is FormatMatch.INVALID
    with pytest.raises(BadHeader, match='positive multiple'):
        RawHardDisk(malformed)
