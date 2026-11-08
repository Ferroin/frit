# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.file.container._libarchive.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.container._libarchive',
    'frit.file.container.zip',
    'pytest',
    'shutil',
    'typing',
)

from shutil import copyfile
from typing import TYPE_CHECKING

import pytest

import frit.file.container._libarchive as libarchive_module

from frit.file.container.zip import LibArchiveZip

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import BinaryIO, Final


def test_init_failure_closes_file(
    get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A failure while opening the archive MUST close the archive file and propagate.'''
    path = tmp_path / 'case1.zip'
    copyfile(get_test_data('case1.zip'), path)
    opened: list[BinaryIO] = []

    def fail(file: BinaryIO, format: str) -> None:
        opened.append(file)
        raise OSError('simulated libarchive failure')

    monkeypatch.setattr(libarchive_module.libarchive, 'SeekableArchive', fail)

    with pytest.raises(OSError, match='simulated libarchive failure'):
        LibArchiveZip(path)

    assert len(opened) == 1
    assert opened[0].closed
