# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for DOSBox Pure ZIP packages.'''

import zipfile

from typing import TYPE_CHECKING

from frit.core.formats import REGISTRY
from frit.core.formats.dosbox.pure import DOSZ
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path


def test_dosz_detection_and_members(tmp_path: Path) -> None:
    path = tmp_path / 'game.dosz'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('GAME/', b'')
        archive.writestr('GAME/START.BAT', b'@echo off\r\n')
    assert (DOSZ, FormatMatch.FULL_MATCH) in REGISTRY.detect_format(path)
    assert DOSZ.file_match(path, ignore_extensions=True) is FormatMatch.NO_MATCH
    rom = DOSZ(path)
    assert rom.headers['DOSBox Pure ZIP directory']['Members'].value == ['GAME/START.BAT']


def test_dosz_empty_or_damaged_archive(tmp_path: Path) -> None:
    empty = tmp_path / 'empty.dosz'
    with zipfile.ZipFile(empty, 'w'):
        pass
    assert DOSZ.file_match(empty) is FormatMatch.FULL_MATCH

    damaged = tmp_path / 'damaged.dosz'
    damaged.write_bytes(b'PK\x03\x04' + bytes(30))
    assert DOSZ.file_match(damaged) is FormatMatch.BAD_STRUCTURE
