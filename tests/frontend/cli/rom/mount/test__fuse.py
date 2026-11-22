# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for mounting ROMs with FUSE through mfusepy.'''

import errno
import os
import stat
import sys

from typing import TYPE_CHECKING, cast
lazy import types

import pytest

lazy import frit.frontend.cli.rom.mount._fuse as fuse_module

lazy from frit.frontend.cli.rom.mount._tree import MountTree
lazy from tests.core.rom.fs.helpers import LINKED_TREE, MemoryFile, MemoryImage

if TYPE_CHECKING:
    from frit.core.rom.base import ROM

pytestmark = pytest.mark.skipif(os.name == 'nt', reason='FUSE is only used on UNIX-like systems')


@pytest.fixture
def operations() -> fuse_module.FuseOperations:
    image = MemoryImage(LINKED_TREE)
    image._children['meta'] = MemoryFile(image, 'meta', b'x' * 513, metadata={'created': '1970-01-01T00:00:05+00:00', 'mode': 0o100640})
    tree = MountTree(cast('ROM', {'fs0': image}), symlinks='link', default_time=7)
    return fuse_module.FuseOperations(tree, size=1025)


def test_getattr(operations: fuse_module.FuseOperations) -> None:
    '''Attributes MUST give the type, read-only permissions, size, and timestamps of entries, owned by the mounting user.'''
    root = operations.getattr('/')
    assert root == {
        'st_mode': stat.S_IFDIR | 0o555, 'st_size': 0, 'st_nlink': 2, 'st_uid': os.getuid(), 'st_gid': os.getgid(),
        'st_mtime': 7, 'st_atime': 7, 'st_ctime': 7, 'st_blocks': 0,
    }
    meta = operations.getattr('/fs0/meta', 3)
    assert (meta['st_mode'], meta['st_size'], meta['st_nlink'], meta['st_blocks'], meta['st_birthtime']) == (
        stat.S_IFREG | 0o440, 513, 1, 2, 5_000_000_000)
    assert operations.getattr('/fs0/rel')['st_mode'] == stat.S_IFLNK | 0o777


@pytest.mark.parametrize('path, code', (('/missing', errno.ENOENT), ('/fs0/dir/f/x', errno.ENOTDIR)))
def test_getattr_errors(operations: fuse_module.FuseOperations, path: str, code: int) -> None:
    '''Lookup failures MUST be reported with error numbers that mfusepy passes to the kernel.'''
    with pytest.raises(OSError) as error:
        operations.getattr(path)
    assert error.value.errno == code


def test_readdir(operations: fuse_module.FuseOperations) -> None:
    '''Listings MUST include the dot entries and every visible child.'''
    assert operations.readdir('/', 0) == ['.', '..', 'fs0']
    assert operations.readdir('/fs0/dir', 0) == ['.', '..', 'f', 'up', 'abs', 'escape', 'self']


def test_readlink(operations: fuse_module.FuseOperations) -> None:
    '''Link targets MUST be rewritten to stay inside the filesystem containing them.'''
    assert operations.readlink('/fs0/dir/abs') == '../dir/f'


def test_read(operations: fuse_module.FuseOperations) -> None:
    '''Files MUST be readable at any offset through the handle returned when opening them.'''
    handle = operations.open('/fs0/dir/f', os.O_RDONLY)
    assert operations.read('/fs0/dir/f', 2, 1, handle) == b'at'
    assert operations.read(None, 10, 4, handle) == b''
    assert operations.release('/fs0/dir/f', handle) == 0
    with pytest.raises(OSError) as error:
        operations.read(None, 1, 0, handle)
    assert error.value.errno == errno.EBADF


@pytest.mark.parametrize('flags', (os.O_WRONLY, os.O_RDWR))
def test_open_for_writing(operations: fuse_module.FuseOperations, flags: int) -> None:
    '''Opening files for writing MUST fail with EROFS.'''
    with pytest.raises(OSError) as error:
        operations.open('/fs0/dir/f', flags)
    assert error.value.errno == errno.EROFS


def test_statfs(operations: fuse_module.FuseOperations) -> None:
    '''The filesystem MUST report the size of the ROM, with no free space.'''
    result = operations.statfs('/')
    assert (result['f_blocks'], result['f_bfree'], result['f_bavail'], result['f_bsize'], result['f_namemax']) == (3, 0, 0, 512, 255)


def test_use_ns() -> None:
    '''Timestamps MUST be passed to mfusepy in nanoseconds.'''
    assert fuse_module.FuseOperations.use_ns is True


@pytest.mark.parametrize('platform, subtype', (('linux', {'subtype': 'frit'}), ('darwin', {})))
def test_mount(operations: fuse_module.FuseOperations, monkeypatch: pytest.MonkeyPatch, platform: str, subtype: dict[str, str]) -> None:
    '''Mounting MUST run read-only on one thread in the foreground, with escaped options.'''
    calls: list[tuple[object, str, dict[str, object]]] = []
    module = types.ModuleType('mfusepy')
    monkeypatch.setattr(module, 'FUSE', lambda ops, mountpoint, **kwargs: calls.append((ops, mountpoint, kwargs)), raising=False)
    monkeypatch.setitem(sys.modules, 'mfusepy', module)
    monkeypatch.setattr(fuse_module.sys, 'platform', platform)
    tree = MountTree(cast('ROM', {}), symlinks='link', default_time=0)
    fuse_module.mount(tree, '/mnt', name='a,b\\c', size=1)
    [(ops, mountpoint, kwargs)] = calls
    assert isinstance(ops, fuse_module.FuseOperations)
    assert mountpoint == '/mnt'
    assert kwargs == {'foreground': True, 'nothreads': True, 'ro': True, 'fsname': 'frit:a\\,b\\\\c'} | subtype
