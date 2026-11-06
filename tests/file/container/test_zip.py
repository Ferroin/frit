# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for archive-to-archive copying.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.container.zip',
    'frit.file.node',
    'pytest',
    'typing',
    'zipfile',
)

from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest

from frit.file.container.zip import Zip
from frit.file.node import File

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


@pytest.mark.parametrize('members', (
    (),
    (('alpha.bin', b'first'), ('nested/beta.bin', b'second')),
    (('r', b'literal r'), ('other.bin', b'other contents')),
))
def test_copy_archive(members: tuple[tuple[str, bytes], ...], tmp_path: Path) -> None:
    '''Copying an archive MUST retain each member name and its own contents.'''
    source_path = tmp_path / 'source.zip'
    target_path = tmp_path / 'target.zip'

    with ZipFile(source_path, 'w') as source:
        for name, data in members:
            source.writestr(name, data)

    result = Zip.create(Zip(source_path), target_path)

    assert isinstance(result, Zip)
    assert result.path == target_path

    with ZipFile(target_path) as target:
        assert target.namelist() == [name for name, _ in members]

        for name, data in members:
            assert target.read(name) == data


def test_copy_single_file(tmp_path: Path) -> None:
    '''Archive dispatch MUST retain support for regular files.'''
    source_path = tmp_path / 'source.bin'
    source_path.write_bytes(b'contents')
    target_path = tmp_path / 'target.zip'

    Zip.create(File(source_path), target_path)

    with ZipFile(target_path) as target:
        assert target.namelist() == ['source.bin']
        assert target.read('source.bin') == b'contents'
