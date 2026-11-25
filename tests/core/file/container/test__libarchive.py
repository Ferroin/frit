# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.container._libarchive.'''

from typing import TYPE_CHECKING
lazy from zipfile import ZipFile

import pytest

from tests.helpers import requires_native
lazy import frit.core.file.container._libarchive as libarchive_module

lazy from frit.core.file.container.seven_zip import LibArchiveSevenZip
lazy from frit.native.archive import ArchiveError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.file.tempfile import SpooledCompressedTempFile

# Every test here exercises the backend that frit.native.archive provides.
pytestmark: Final = requires_native('archive')


def test_init_failure(tmp_path: Path) -> None:
    '''A failure while opening the archive MUST propagate.'''
    path = tmp_path / 'broken.7z'
    path.write_bytes(b'This is not a 7-Zip archive.\n' * 0x40)

    with pytest.raises(ArchiveError, match='Unrecognized archive format'):
        LibArchiveSevenZip(path)


def test_structure_match(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Structure matching MUST accept only archives of the format of the class.'''
    other = tmp_path / 'other.7z'
    other.write_bytes(b'This is not a 7-Zip archive.\n' * 0x40)

    assert LibArchiveSevenZip._structure_match(get_test_data('case1.7z'))
    assert not LibArchiveSevenZip._structure_match(get_test_data('case1.zip'))
    assert not LibArchiveSevenZip._structure_match(other)


def test_members_and_failed_member(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Members MUST be listed, and a failure while opening a member MUST discard the temporary file and propagate.'''
    archive = LibArchiveSevenZip(get_test_data('case1.7z'))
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
    ('case1.7z', ('test.dat', 'test.dat')),
    ('case2.7z', ('test.dat', 'test.dat', 'test.bps', 'test.dat', 'test.ups', 'test.ups')),
))
def test_read_order(name: str, order: tuple[str, ...], get_test_data: Callable[[str], Path]) -> None:
    '''Members MUST read correctly when read again, after later members, and after earlier members.'''
    archive = LibArchiveSevenZip(get_test_data(name))

    # The ZIP archives of the same name hold the same members.
    with ZipFile(get_test_data(name.replace('.7z', '.zip'))) as reference:
        for member in order:
            with archive.open_member(member) as data:
                assert data.read() == reference.read(member), member


def test_member_prefixes(get_test_data: Callable[[str], Path]) -> None:
    '''The archive's members MUST be read in order and remain accessible after a bulk read.'''
    archive = LibArchiveSevenZip(get_test_data('case2.7z'))
    files = tuple(member for member in archive.file_members if member != 'test.bps')
    with ZipFile(get_test_data('case2.zip')) as reference:
        assert archive.read_member_prefixes(files, 32) == {member: reference.read(member)[:32] for member in files}
        with archive.open_member(files[0]) as data:
            assert data.read() == reference.read(files[0])


def test_missing_member(get_test_data: Callable[[str], Path]) -> None:
    '''Opening a member that does not exist MUST raise instead of reading other data, and MUST leave the archive usable.'''
    archive = LibArchiveSevenZip(get_test_data('case1.7z'))

    with pytest.raises(KeyError):
        archive.open_member('missing.dat')

    with ZipFile(get_test_data('case1.zip')) as reference, archive.open_member('test.dat') as data:
        assert data.read() == reference.read('test.dat')
