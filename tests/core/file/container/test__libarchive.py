# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.container._libarchive.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.container._libarchive',
    'frit.core.file.container.zip',
    'frit.native.archive',
    'pytest',
    'typing',
    'zipfile',
)

from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest

import frit.core.file.container._libarchive as libarchive_module

from frit.core.file.container.zip import LibArchiveZip
from frit.native.archive import ArchiveError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.file.tempfile import SpooledCompressedTempFile


def test_init_failure(tmp_path: Path) -> None:
    '''A failure while opening the archive MUST propagate.'''
    path = tmp_path / 'broken.zip'
    path.write_bytes(b'This is not a ZIP archive.\n' * 0x40)

    with pytest.raises(ArchiveError, match='Unrecognized archive format'):
        LibArchiveZip(path)


def test_structure_match(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Structure matching MUST accept only archives of the format of the class.'''
    other = tmp_path / 'other.zip'
    other.write_bytes(b'This is not a ZIP archive.\n' * 0x40)

    assert LibArchiveZip._structure_match(get_test_data('case1.zip'))
    assert not LibArchiveZip._structure_match(get_test_data('case1.7z'))
    assert not LibArchiveZip._structure_match(other)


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


def test_missing_member(get_test_data: Callable[[str], Path]) -> None:
    '''Opening a member that does not exist MUST raise instead of reading other data, and MUST leave the archive usable.'''
    path = get_test_data('case1.zip')
    archive = LibArchiveZip(path)

    with pytest.raises(KeyError):
        archive.open_member('missing.dat')

    with ZipFile(path) as reference, archive.open_member('test.dat') as data:
        assert data.read() == reference.read('test.dat')
