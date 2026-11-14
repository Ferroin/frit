# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File fixtures for container command tests.'''

from __future__ import annotations

__lazy_modules__: Final = ('gzip', 'pytest', 'typing', 'zipfile')

import gzip

from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


@pytest.fixture
def zip_file(tmp_path: Path) -> Path:
    '''Create a ZIP archive holding a single file.'''
    path = tmp_path / 'set.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr('game.bin', b'data')

    return path


@pytest.fixture
def gzip_file(tmp_path: Path) -> Path:
    '''Create a gzip-compressed file.'''
    path = tmp_path / 'game.bin.gz'
    path.write_bytes(gzip.compress(b'data'))
    return path
