# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback detection and raw disk parts using synthetic D88 disk images.'''

from typing import TYPE_CHECKING
lazy import hashlib

from frit.core.formats.fallback import GenericD88
from frit.core.rom.base import ROMMedia
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch
lazy from tests.core.rom.magnetic.disk.d88image import d88, sector
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def test_generic_d88(tmp_path: Path) -> None:
    disk = d88((sector(0, 0, 1, bytes(256), count=1),), media=0x10, protect=0x10)
    second = d88([None], name=b'SECOND', media=0x40)
    path = tmp_path / 'disk.d88'
    path.write_bytes(disk + second)

    assert FORMAT_REGISTRY['d88'] is GenericD88
    assert FORMAT_REGISTRY.detect_format(path) == [(GenericD88, FormatMatch.FULL_MATCH)]
    for ext in ('.88d', '.98d', '.d77', '.d98', '.u88'):
        alias = tmp_path / f'disk{ext}'
        alias.write_bytes(disk)
        assert FORMAT_REGISTRY.detect_format(alias) == [(GenericD88, FormatMatch.FULL_MATCH)]
    rom = GenericD88(path)
    check_ids(rom, path.read_bytes())
    assert rom.media is ROMMedia.UNKNOWN
    assert rom.filesystems == (None, None)
    assert rom.info['disks'] == (
        {'name': 'TESTDISK', 'media_type': '2DD', 'write_protected': True, 'filesystem': None},
        {'name': 'SECOND', 'media_type': '1DD', 'write_protected': False, 'filesystem': None},
    )
    assert rom['disk01'].read() == disk
    assert rom['disk02'].read() == second
    assert rom.hashes['sha256'] == hashlib.sha256(disk + second).hexdigest()

    renamed = tmp_path / 'renamed.bin'
    renamed.write_bytes(disk)
    assert GenericD88.file_match(renamed) is FormatMatch.NO_MATCH
    assert GenericD88.file_match(renamed, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH

    damaged = tmp_path / 'damaged.d88'
    damaged.write_bytes(disk[:-1])
    assert GenericD88.file_match(damaged) is FormatMatch.BAD_STRUCTURE
