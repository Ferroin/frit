# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.file.container.seven_zip'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.container.seven_zip',
    'frit.file.tempfile',
    'py7zr',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import py7zr
import pytest

import frit.file.container.seven_zip as seven_zip

from frit.file.container.seven_zip import SevenZip, _Factory
from frit.file.tempfile import SpooledCompressedTempFile

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

MEMBERS: Final = (
    ('a.txt', b'AAAA'),
    ('b.bin', b'BBBBBBBB'),
    ('sub/c.dat', b'CCC'),
)


def make_archive(tmp_path: Path) -> Path:
    '''Create a 7-Zip archive containing two files, a directory, and a nested file.'''
    path = tmp_path / 'archive.7z'
    directory = tmp_path / 'empty'
    directory.mkdir()
    with py7zr.SevenZipFile(path, 'w') as archive:
        for name, data in MEMBERS:
            archive.writestr(data, name)
        archive.write(directory, 'empty')
    return path


def test_open_member_contents(tmp_path: Path) -> None:
    '''Each member MUST return only its own contents from position 0, in any order.'''
    archive = SevenZip(make_archive(tmp_path))
    for name, data in (*MEMBERS, *reversed(MEMBERS), MEMBERS[0]):
        with archive.open_member(name) as member:
            assert member.tell() == 0
            assert member.read() == data


def test_open_member_missing(tmp_path: Path) -> None:
    '''Unknown members MUST raise KeyError.'''
    with pytest.raises(KeyError):
        SevenZip(make_archive(tmp_path)).open_member('missing')


def test_open_member_directory(tmp_path: Path) -> None:
    '''Directory members MUST produce an empty file.'''
    with SevenZip(make_archive(tmp_path)).open_member('empty') as member:
        assert member.read() == b''


def test_open_member_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failed extraction MUST close its temporary file and leave the archive usable.'''
    archive = SevenZip(make_archive(tmp_path))
    created: list[SpooledCompressedTempFile] = []

    def record() -> SpooledCompressedTempFile:
        created.append(SpooledCompressedTempFile())
        return created[-1]

    def fail(self: _Factory, filename: str) -> None:
        raise RuntimeError('Unexpected failure')

    monkeypatch.setattr(seven_zip, 'SpooledCompressedTempFile', record)
    monkeypatch.setattr(_Factory, 'create', fail)
    with pytest.raises(RuntimeError, match='Unexpected failure'):
        archive.open_member('a.txt')
    assert created[0].closed
    monkeypatch.undo()
    with archive.open_member('b.bin') as member:
        assert member.read() == b'BBBBBBBB'


def test_factory_rejects_other_members() -> None:
    '''The writer factory MUST refuse members other than the requested one.'''
    with SpooledCompressedTempFile() as file:
        with pytest.raises(RuntimeError, match='Unexpected 7-Zip member'):
            _Factory(file, 'a.txt').create('b.bin')


def test_extract_all(tmp_path: Path) -> None:
    '''Extracting every member MUST write each member's own data.'''
    archive = SevenZip(make_archive(tmp_path))
    target = tmp_path / 'out'
    archive.extract_all(target)
    for name, data in MEMBERS:
        assert (target / name).read_bytes() == data
