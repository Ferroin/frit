# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for node locking and archive paths.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'concurrent.futures',
    'frit.file.container.zip',
    'frit.file.node',
    'pytest',
    'threading',
    'typing',
    'zipfile',
)

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest

from frit.file.container.zip import Zip
from frit.file.node import ArchiveMemberDirectory, ArchiveMemberFile, _node_lock, get_node

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def test_node_lock_exception(tmp_path: Path) -> None:
    '''An exception MUST release the key for the next operation.'''
    with pytest.raises(ValueError):
        with _node_lock(tmp_path):
            raise ValueError('failure')
    with _node_lock(tmp_path):
        pass


def test_node_lock_contention(tmp_path: Path) -> None:
    '''A waiting thread MUST acquire the key after exceptional release.'''
    waiting = Event()

    def acquire() -> None:
        waiting.set()
        with _node_lock(tmp_path):
            pass

    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(ValueError):
            with _node_lock(tmp_path):
                future = pool.submit(acquire)
                assert waiting.wait(5)
                assert not future.done()
                with _node_lock(tmp_path / 'other'):
                    pass
                raise ValueError('failure')
        future.result(timeout=5)


def test_archive_member_component_matching(tmp_path: Path) -> None:
    '''Prefix collisions MUST NOT hide files or invent directories.'''
    path = tmp_path / 'members.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('foo', b'first')
        archive.writestr('foobar', b'second')
        archive.writestr('dir/child', b'nested')
        archive.writestr('empty/', b'')
    get_node(path, Zip)
    member = get_node(path / 'foo')
    assert isinstance(member, ArchiveMemberFile)
    with member.open('r') as source:
        assert source.read() == b'first'
    assert isinstance(get_node(path / 'dir'), ArchiveMemberDirectory)
    assert isinstance(get_node(path / 'empty'), ArchiveMemberDirectory)
    for missing in ('fo', 'di', 'missing'):
        with pytest.raises(ValueError, match='does not exist within archive'):
            get_node(path / missing)


def test_archive_children(tmp_path: Path) -> None:
    '''Enumeration MUST include each direct file and implicit or explicit directory once.'''
    path = tmp_path / 'tree.zip'
    with ZipFile(path, 'w') as archive:
        for name in ('root', 'dir/a', 'dir/deep/b', 'dir/deep/c', 'empty/'):
            archive.writestr(name, b'contents')
    node = get_node(path, Zip)
    assert tuple(child.name for child in node.children) == ('root', 'dir', 'empty')
    directory = get_node(path / 'dir', ArchiveMemberDirectory)
    assert tuple(child.name for child in directory.children) == ('a', 'deep')
    deep = get_node(path / 'dir' / 'deep', ArchiveMemberDirectory)
    assert tuple(child.name for child in deep.children) == ('b', 'c')
    assert not get_node(path / 'empty', ArchiveMemberDirectory).children


def test_empty_archive_children(tmp_path: Path) -> None:
    '''Empty archives MUST enumerate no children.'''
    path = tmp_path / 'empty.zip'
    with ZipFile(path, 'w'):
        pass
    assert not Zip(path).children
