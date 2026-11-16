# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Fujitsu FM Towns floppy disk images.

   FM Towns floppy disks use the MS-DOS FAT filesystem, usually on 1.2 MiB 2HD disks
   with 1024-byte sectors like those of the NEC PC-98.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._helpers.d88',
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.fs.fat',
    'frit.core.rom.hash',
    'frit.core.rom.magnetic',
    'frit.core.types.frozen',
    'typing',
)

from typing import TYPE_CHECKING

from .._helpers.d88 import D88ROM, MEDIA_2HD
from .._platform import Platform
from ...rom.base import FileSizeConstraint
from ...rom.fs.fat import MEDIA_GEOMETRY, PC98_2HD_GEOMETRY, FATImage
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final, Self

    from .._helpers.d88 import D88Disk
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PLATFORM: Final = Platform.FUJITSU_FM_TOWNS

HDM_SIZE: Final = 77 * 2 * 8 * 0x400

# The PC-98 2HD geometry replaces that of 160 KiB disks, which share its media descriptor.
_GEOMETRIES: Final = frozendict({**MEDIA_GEOMETRY, **PC98_2HD_GEOMETRY})


def open_fat(source: ROBinary) -> FATImage | None:
    '''Open a FAT volume, using the PC-98 2HD geometry for disks without a BIOS parameter block.'''
    try:
        return FATImage(source, media_fallback=True, geometries=_GEOMETRIES)
    except ValueError:
        return None


class FMTownsD88(
    D88ROM,
    meta=_MagneticROMMeta,
    name='Fujitsu FM Towns Disk Image (D88)',
    id='fujitsu-fm-towns-d88',
    aliases=frozenset({
        'fmt-d88',
    }),
    file_extensions=frozenset({
        '.d88',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=0x2b0,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for FM Towns floppy disk images in D88 format.

       Files are reported as heuristic matches if a disk in them is a 2HD disk or holds a
       FAT volume. The FAT filesystem is read from the sectors of each disk in logical
       order, using the sector count and size of its first track.'''
    __slots__ = ()

    @classmethod
    def _open_filesystem(cls: type[FMTownsD88], disk: D88Disk, source: ROBinary) -> FATImage | None:
        if not disk.tracks or not disk.tracks[0]:
            return None
        first = disk.tracks[0]
        return open_fat(disk.stream(source, len(first), 0x80 << min(first[0].size_code, 7), first=min(s.record for s in first)))

    @classmethod
    def _platform_match(cls: type[FMTownsD88], disk: D88Disk, source: ROBinary) -> bool:
        return disk.media == MEDIA_2HD or cls._open_filesystem(disk, source) is not None


class FMTownsHDM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Fujitsu FM Towns Disk Image (HDM)',
    id='fujitsu-fm-towns-hdm',
    aliases=frozenset({
        'fmt-hdm',
    }),
    file_extensions=frozenset({
        '.hdm',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=HDM_SIZE,
        maximum=HDM_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for FM Towns 2HD floppy disk images in HDM format.

       HDM images hold the 1024-byte sectors of 77 cylinders, 2 heads, and 8 sectors per
       track, in order. Files are reported as heuristic matches if they hold a FAT volume,
       which is exposed as the `data` part.'''
    __slots__ = ('_filesystem',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._filesystem = open_fat(self._parts['patched'])
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @classmethod
    def _heuristic_match(cls: type[FMTownsHDM], file: ROBinary, size: int) -> bool:
        return open_fat(file) is not None

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem on the disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }
