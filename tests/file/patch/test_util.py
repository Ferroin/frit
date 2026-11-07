# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.file.patch.util'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file',
    'frit.file.patch.util',
    'typing',
)

from typing import TYPE_CHECKING

from frit.file import open_file
from frit.file.patch.util import read_patch_data

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def test_read_patch_data_path(tmp_path: Path) -> None:
    '''Paths are read completely.'''
    path = tmp_path / 'patch.bin'
    path.write_bytes(b'patch data')
    assert read_patch_data(path) == b'patch data'


def test_read_patch_data_file_info(tmp_path: Path) -> None:
    '''FileObjectInfo streams are read from the start and their position is restored.'''
    path = tmp_path / 'patch.bin'
    path.write_bytes(b'patch data')
    info = open_file(path)
    info.file.seek(6)
    assert read_patch_data(info) == b'patch data'
    assert info.file.tell() == 6
