# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Path resolution beneath the virtual root, including symbolic links confined to their filesystem.'''

from __future__ import annotations

__lazy_modules__: Final = ('frit.core.rom.base', 'frit.core.rom.fs.access', 'pytest', 'tests.core.rom.fs.helpers', 'typing')

from typing import TYPE_CHECKING, cast

import pytest

from frit.core.rom.base import ROMFSDir, ROMFSFile
from frit.core.rom.fs.access import MAX_SYMLINKS, follow_link, list_entries, resolve_entries, resolve_path, stat_entry
from tests.core.rom.fs.helpers import LINKED_TREE, MemoryFile, MemoryImage

if TYPE_CHECKING:
    from typing import Final

    from frit.core.rom.base import ROM


def as_rom(parts: dict[str, object]) -> ROM:
    '''resolve_path only uses the mapping interface of a ROM.'''
    return cast('ROM', parts)


@pytest.fixture
def rom() -> ROM:
    return as_rom({'fs0': MemoryImage(LINKED_TREE), 'data': object()})


@pytest.mark.parametrize('path', (
    'fs0/rel', 'fs0/chain', 'fs0/dir/abs', 'fs0/dir/escape', 'fs0/dirlink/f', 'fs0/dir/up/dir/f', 'fs0/root/rel', 'fs0/dir/self/f',
))
def test_followed_links(rom: ROM, path: str) -> None:
    '''Absolute targets start at the filesystem root and `..` in targets stops there.'''
    name, entry = resolve_path(rom, path)
    assert isinstance(entry, ROMFSFile)
    assert name == 'f'
    assert entry.read() == b'data'


def test_final_link_not_followed(rom: ROM) -> None:
    name, entry = resolve_path(rom, 'fs0/dirlink', follow=False)
    assert name == 'dirlink'
    assert isinstance(entry, ROMFSFile)
    assert isinstance(resolve_path(rom, 'fs0/dirlink/', follow=False)[1], ROMFSDir)
    assert isinstance(resolve_path(rom, 'fs0/dirlink')[1], ROMFSDir)
    assert [name for name, _ in resolve_entries(rom, 'fs0/dirlink/..')] == ['/', 'fs0']


@pytest.mark.parametrize(('path', 'message'), (
    ('fs0/dangling', 'Dangling symbolic link: missing'),
    ('fs0/loop', 'Too many levels of symbolic links'),
    ('fs0/through', 'Not a directory: f'),
    ('fs0/rel/', 'Not a directory'),
    ('fs0/rel/.', 'Not a directory'),
    ('fs0/missing', 'No such ROM path'),
    ('fs0/../..', 'escapes'),
))
def test_invalid_links(rom: ROM, path: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        resolve_path(rom, path)


def test_link_limit() -> None:
    tree = {f'l{index}': f'l{index + 1}' for index in range(MAX_SYMLINKS)} | {f'l{MAX_SYMLINKS}': b'end'}
    entry = resolve_path(as_rom({'fs0': MemoryImage(tree)}), 'fs0/l0')[1]
    assert isinstance(entry, ROMFSFile)
    assert entry.read() == b'end'
    tree = {f'l{index}': f'l{index + 1}' for index in range(MAX_SYMLINKS + 1)} | {f'l{MAX_SYMLINKS + 1}': b'end'}
    with pytest.raises(ValueError, match='Too many'):
        resolve_path(as_rom({'fs0': MemoryImage(tree)}), 'fs0/l0')


def test_follow_link(rom: ROM) -> None:
    stack = resolve_entries(rom, 'fs0/dir/up', follow=False)
    assert [name for name, _ in follow_link(stack)] == ['/', 'fs0']


def test_listing_and_stat(rom: ROM) -> None:
    listing = list_entries(*resolve_path(rom, 'fs0', follow=False))
    assert {'name': 'rel', 'type': 'symlink', 'target': 'dir/f'} in listing
    assert {'name': 'dir', 'type': 'directory'} in listing
    assert list_entries(*resolve_path(rom, 'fs0/rel', follow=False)) == [{'name': 'rel', 'type': 'symlink', 'target': 'dir/f'}]
    assert stat_entry(*resolve_path(rom, 'fs0/rel', follow=False)) == {'name': 'rel', 'type': 'symlink', 'target': 'dir/f', 'size': 0}
    assert stat_entry(*resolve_path(rom, 'fs0/rel')) == {'name': 'f', 'type': 'file', 'size': 4}


def test_stat_files_in_metadata() -> None:
    '''Files held in metadata, such as resource forks, MUST be reported by size so that results remain serializable.'''
    image = MemoryImage({})
    entry = MemoryFile(image, 'data', b'data', metadata={'resource_fork': MemoryFile(image, 'data', b'fork!'), 'flags': 0})
    assert stat_entry('data', entry) == {'resource_fork_size': 5, 'flags': 0, 'name': 'data', 'type': 'file', 'size': 4}
