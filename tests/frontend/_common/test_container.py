# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the directory trees of container contents shared by the frontends.'''

from io import BytesIO
from typing import TYPE_CHECKING
lazy from unittest.mock import MagicMock

import pytest

lazy from frit.core.file.node import Archive, CompressedFile, Container
lazy from frit.frontend._common.container import File, UnsupportedContainerError, container_tree, resolve_entry

if TYPE_CHECKING:
    from typing import Self


class _Unseekable(BytesIO):
    '''A stream that cannot seek relative to its end.'''

    __slots__ = ()

    def seek(self: Self, offset: int, whence: int = 0, /) -> int:
        if whence == 2:
            raise NotImplementedError
        return super().seek(offset, whence)


def _archive(*members: str, recorded: int | None = None) -> MagicMock:
    '''Return an archive with `members`, each holding its own name, which records `recorded` as the size of each.'''
    archive = MagicMock(spec=Archive)
    archive.members = members
    archive.open_member.side_effect = lambda member: BytesIO(member.encode())
    archive.member_recorded_size.return_value = recorded
    return archive


def test_archive_tree() -> None:
    '''Archive members MUST form a directory tree, using normalized destinations, without opening member data.'''
    archive = _archive('a/b.bin', 'a/c/', 'd.bin', './e.bin', '/abs.bin', '../up.bin', 'x/../y.bin')
    root = container_tree(archive)
    assert set(root) == {'a', 'abs.bin', 'd.bin', 'e.bin', 'up.bin', 'x'}
    assert resolve_entry(root, '/x/y.bin')[0] == 'y.bin'
    a = root['a']
    assert isinstance(a, dict)
    assert a['c'] == {}
    archive.open_member.assert_not_called()
    file = a['b.bin']
    assert isinstance(file, File)
    with file.opener() as stream:
        assert stream.read() == b'a/b.bin'


@pytest.mark.parametrize('members', (('a', 'a/b'), ('a/b', 'a'), ('a/', 'a'), ('a', 'a')))
def test_archive_conflicts(members: tuple[str, ...]) -> None:
    '''Duplicate files and paths used as both files and directories MUST be rejected.'''
    with pytest.raises(ValueError, match='Conflicting archive paths'):
        container_tree(_archive(*members))


def test_compressed_file_tree() -> None:
    '''A compressed file MUST be presented as a single file named after its contents.'''
    compressed = MagicMock(spec=CompressedFile)
    compressed.file_name = 'game.bin'
    compressed.open.side_effect = lambda mode: BytesIO(b'data')
    compressed.recorded_size.return_value = None
    root = container_tree(compressed)
    assert list(root) == ['game.bin']
    file = root['game.bin']
    assert isinstance(file, File)
    assert file.size() == 4


def test_unsupported_container() -> None:
    '''Containers that are neither archives nor compressed files MUST be rejected.'''
    container = MagicMock(spec=Container)
    container.path = 'image.iso'
    with pytest.raises(UnsupportedContainerError, match='Cannot access the contents of image.iso'):
        container_tree(container)


def test_file_size() -> None:
    '''The recorded size MUST be used when there is one, and the data measured otherwise, even without end seeks.'''
    assert File(opener=lambda: pytest.fail('opened'), recorded_size=lambda: 7).size() == 7
    assert File(opener=lambda: BytesIO(b'abc'), recorded_size=lambda: None).size() == 3
    assert File(opener=lambda: _Unseekable(b'abcde')).size() == 5


def test_resolve_entry() -> None:
    '''POSIX paths MUST resolve beneath the root, rejecting escapes, missing entries, and files used as directories.'''
    root = container_tree(_archive('a/b.bin', 'c.bin'))
    assert resolve_entry(root, '/') == ('/', root)
    assert resolve_entry(root, '') == ('/', root)
    assert resolve_entry(root, 'a/./b.bin')[0] == 'b.bin'
    assert resolve_entry(root, 'a/../c.bin')[0] == 'c.bin'
    assert resolve_entry(root, 'a/')[0] == 'a'
    with pytest.raises(ValueError, match='escapes'):
        resolve_entry(root, '..')
    with pytest.raises(FileNotFoundError):
        resolve_entry(root, 'missing')
    with pytest.raises(NotADirectoryError, match='Not a directory: c.bin'):
        resolve_entry(root, 'c.bin/x')
    with pytest.raises(NotADirectoryError, match='Not a directory: c.bin/'):
        resolve_entry(root, 'c.bin/')
