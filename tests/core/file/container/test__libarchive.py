# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.container._libarchive.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.container._libarchive',
    'frit.core.file.container.zip',
    'pytest',
    'shutil',
    'typing',
    'zipfile',
)

from shutil import copyfile
from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest

import frit.core.file.container._libarchive as libarchive_module

from frit.core.file.container.zip import LibArchiveZip

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import BinaryIO, Final

    from frit.core.file.tempfile import SpooledCompressedTempFile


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


def test_members_and_failed_member(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Members MUST be listed, and a failure while opening a member MUST discard the temporary file and propagate.'''
    archive = LibArchiveZip(get_test_data('case1.zip'))
    assert archive.members == ('test.dat',)
    created: list[SpooledCompressedTempFile] = []
    real = libarchive_module.SpooledCompressedTempFile

    def tracking() -> SpooledCompressedTempFile:
        created.append(real())
        return created[-1]

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError('simulated copy failure')

    monkeypatch.setattr(libarchive_module, 'SpooledCompressedTempFile', tracking)
    monkeypatch.setattr(libarchive_module, 'copy_file_data', fail)

    with pytest.raises(OSError, match='simulated copy failure'):
        archive.open_member('test.dat')

    assert len(created) == 1
    assert created[0].closed


@pytest.mark.parametrize('name, order', (
    ('case1.zip', ('test.dat', 'test.dat')),
    ('case2.zip', ('test.dat', 'test.dat', 'test.bps', 'test.dat', 'test.ups', 'test.ups')),
))
def test_read_order(name: str, order: tuple[str, ...], get_test_data: Callable[[str], Path]) -> None:
    '''Members MUST read correctly when read again, after later members, and after earlier members.'''
    path = get_test_data(name)
    archive = LibArchiveZip(path)

    with ZipFile(path) as reference:
        for member in order:
            with archive.open_member(member) as data:
                assert data.read() == reference.read(member), member


def test_rewind_missing_entry(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Failing to find the entry again while rewinding MUST raise instead of reading other data.'''
    archive = LibArchiveZip(get_test_data('case1.zip'))

    with archive.open_member('test.dat'):
        pass

    monkeypatch.setattr(libarchive_module.libarchive.Archive, '__iter__', lambda _self: iter(()))

    with pytest.raises(RuntimeError, match='not found while rewinding'):
        archive.open_member('test.dat')
