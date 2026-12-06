# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Mounting the virtual root of a ROM as a read-only filesystem on the host.

   FUSE is used through mfusepy on UNIX-like systems, and Dokany 2.x through
   ctypes on Windows.'''

from typing import TYPE_CHECKING
lazy import os
lazy import zlib

lazy import click

lazy from ._tree import MountTree
lazy from ..._paths import split_container_path
lazy from ...util import processing_status

if TYPE_CHECKING:
    from os import stat_result
    from pathlib import Path

    from frit.core.rom.base import ROM

    from ._tree import ReadOnlyTree


def mount_rom(rom: ROM, romfile: Path, mountpoint: Path, *, symlinks: str) -> None:
    '''Mount the virtual root of `rom`, loaded from `romfile`, read-only at `mountpoint` until it is unmounted.

       `symlinks` is passed to `MountTree`. Entries without recorded modification
       times use that of `romfile`, or of the archive holding it when `romfile` is
       a path inside an archive. Raises ImportError if the FUSE bindings are not
       installed, OSError if FUSE or Dokany cannot be loaded, and RuntimeError if
       mounting fails.'''
    def warn(message: str) -> None:
        click.echo(f'Warning: {message}', err=True)

    # Archive member paths do not exist on disk, so the archive holding the member provides the defaults instead.
    status = (romfile if romfile.exists() else split_container_path(os.fspath(romfile))[0]).stat()
    windows = os.name == 'nt'
    unsafe = ''
    if windows:
        from ._dokan import UNSAFE_CHARACTERS

        unsafe = UNSAFE_CHARACTERS
    with processing_status('Accessing ROM Filesystem'):
        tree = MountTree(rom, symlinks=symlinks, default_time=status.st_mtime_ns, unsafe=unsafe, casefold=windows, warn=warn)
    mount_tree(tree, romfile, mountpoint, status)


def mount_tree[Entry](tree: ReadOnlyTree[Entry], source: Path, mountpoint: Path, status: stat_result) -> None:
    '''Present a read-only tree using the host platform's mount backend.'''
    if os.name == 'nt':
        from . import _dokan

        _dokan.mount(tree, str(mountpoint), name=source.name, size=status.st_size, serial=zlib.crc32(os.fsencode(source.name)))
    else:
        from . import _fuse

        _fuse.mount(tree, str(mountpoint), name=source.name, size=status.st_size)
