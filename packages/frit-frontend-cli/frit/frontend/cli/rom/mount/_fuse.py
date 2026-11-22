# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Mounting a `MountTree` with FUSE through mfusepy, on UNIX-like systems.'''

import stat

from typing import TYPE_CHECKING
lazy import errno
lazy import os
lazy import sys

from ._tree import Kind

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.rom.fs.access import Stack

    from ._tree import MountTree

#: Block size reported by statfs.
_BLOCK_SIZE: Final = 512

_TYPES: Final = frozendict({Kind.DIRECTORY: stat.S_IFDIR, Kind.FILE: stat.S_IFREG, Kind.SYMLINK: stat.S_IFLNK})


def _escape(value: str) -> str:
    '''Escape a FUSE mount option value, which libfuse splits at commas not preceded by a backslash.'''
    return value.replace('\\', '\\\\').replace(',', '\\,')


class FuseOperations:
    '''mfusepy operations presenting a `MountTree` read-only.

       Only the operations defined here are registered with libfuse, which
       rejects the others. Files and directories are owned by the user who
       mounted the filesystem.'''
    __slots__ = ('_tree', '_uid', '_gid', '_size')

    #: Timestamps are passed to mfusepy in nanoseconds.
    use_ns: Final = True

    def __init__(self: Self, tree: MountTree, *, size: int) -> None:
        self._tree = tree
        self._uid = os.getuid()
        self._gid = os.getgid()
        self._size = size

    def _lookup(self: Self, path: str) -> Stack:
        return self._tree.lookup([component for component in path.split('/') if component])

    def getattr(self: Self, path: str, fh: int | None = None) -> dict[str, int]:
        attributes = self._tree.attributes(self._lookup(path))
        result = {
            'st_mode': _TYPES[attributes.kind] | attributes.mode, 'st_size': attributes.size,
            'st_nlink': 2 if attributes.kind is Kind.DIRECTORY else 1, 'st_uid': self._uid, 'st_gid': self._gid,
            'st_mtime': attributes.modified, 'st_atime': attributes.accessed, 'st_ctime': attributes.changed,
            'st_blocks': (attributes.size + _BLOCK_SIZE - 1) // _BLOCK_SIZE,
        }
        if attributes.created is not None:
            result['st_birthtime'] = attributes.created
        return result

    def readdir(self: Self, path: str, fh: int) -> list[str]:
        stack = self._lookup(path)
        return ['.', '..', *(name for name, _ in self._tree.entries(stack))]

    def readlink(self: Self, path: str) -> str:
        return self._tree.readlink(self._lookup(path))

    def open(self: Self, path: str, flags: int) -> int:
        if flags & os.O_ACCMODE != os.O_RDONLY:
            raise OSError(errno.EROFS, 'Read-only file system')
        return self._tree.open(self._lookup(path))

    def read(self: Self, path: str | None, size: int, offset: int, fh: int) -> bytes:
        return self._tree.read(fh, offset, size)

    def release(self: Self, path: str | None, fh: int) -> int:
        self._tree.release(fh)
        return 0

    def statfs(self: Self, path: str) -> dict[str, int]:
        return {
            'f_bsize': _BLOCK_SIZE, 'f_frsize': _BLOCK_SIZE, 'f_blocks': (self._size + _BLOCK_SIZE - 1) // _BLOCK_SIZE,
            'f_bfree': 0, 'f_bavail': 0, 'f_files': 0, 'f_ffree': 0, 'f_favail': 0, 'f_namemax': 255,
        }


def mount(tree: MountTree, mountpoint: str, *, name: str, size: int) -> None:
    '''Mount `tree` read-only at `mountpoint` until it is unmounted or the process is interrupted.

       `name` is reported as the source of the mount, and `size` as the size of the
       filesystem. Requests are handled one at a time on the calling thread.
       Raises OSError if libfuse cannot be loaded, and RuntimeError if mounting fails.'''
    import mfusepy

    # Only Linux supports a subtype, which names the filesystem type `fuse.frit`.
    options = {'subtype': 'frit'} if sys.platform.startswith('linux') else {}
    mfusepy.FUSE(
        FuseOperations(tree, size=size), mountpoint, foreground=True, nothreads=True, ro=True,
        fsname=_escape(f'frit:{name}'), **options,
    )
