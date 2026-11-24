# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Mounting the virtual root of a ROM as a read-only filesystem on the host.

   FUSE is used through mfusepy on UNIX-like systems, and Dokany 2.x through
   ctypes on Windows.'''

from typing import TYPE_CHECKING
lazy import os
lazy import zlib

lazy from ._tree import MountTree
lazy from ...util import processing_status

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.base import ROM


def mount_rom(rom: ROM, romfile: Path, mountpoint: Path, *, symlinks: str) -> None:
    '''Mount the virtual root of `rom`, loaded from `romfile`, read-only at `mountpoint` until it is unmounted.

       `symlinks` is passed to `MountTree`. Entries without recorded modification
       times use that of `romfile`. Raises ImportError if the FUSE bindings are not
       installed, OSError if FUSE or Dokany cannot be loaded, and RuntimeError if
       mounting fails.'''
    status = romfile.stat()
    if os.name == 'nt':
        from . import _dokan

        with processing_status('Accessing ROM Filesystem'):
            tree = MountTree(rom, symlinks=symlinks, default_time=status.st_mtime_ns, unsafe=_dokan.UNSAFE_CHARACTERS, casefold=True)
        _dokan.mount(tree, str(mountpoint), name=romfile.name, size=status.st_size,
                     serial=zlib.crc32(os.fsencode(romfile.name)))
    else:
        from . import _fuse

        with processing_status('Accessing ROM Filesystem'):
            tree = MountTree(rom, symlinks=symlinks, default_time=status.st_mtime_ns)
        _fuse.mount(tree, str(mountpoint), name=romfile.name, size=status.st_size)
