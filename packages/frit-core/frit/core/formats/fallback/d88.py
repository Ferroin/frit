# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format for D88 floppy disk images.'''

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.magnetic.base import MagneticMedia, _MagneticROMMeta
from ...rom.magnetic.disk.d88 import D88ROM, HEADER_SIZE
from ...types.format import PRIORITY_FALLBACK
lazy from ...rom.fs.n88 import open_d88_n88
lazy from ...rom.magnetic.disk.d88 import open_d88_fat

if TYPE_CHECKING:
    from typing import Final, Self

    from ...rom.base import ROMFSImage
    from ...rom.magnetic.disk.d88 import D88Disk
    from ...types.file import ROBinary


class GenericD88(
    D88ROM,
    meta=_MagneticROMMeta,
    name='Generic D88 floppy disk image',
    id='unknown-d88',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({'d88'}),
    file_extensions=frozenset({'.88d', '.98d', '.d77', '.d88', '.d98', '.u88'}),
    fallback=True,
    platform=Platform.UNKNOWN,
    media_types=(MagneticMedia.FLOPPY_8, MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    file_size=FileSizeConstraint(minimum=HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''D88 images with one or more disks and no more specific platform match.'''
    __slots__ = ()

    @classmethod
    def _open_filesystem(cls: type[GenericD88], disk: D88Disk, source: ROBinary) -> ROMFSImage | None:
        filesystem = open_d88_fat(disk, source)
        return filesystem if filesystem is not None else open_d88_n88(disk, source)

    @classmethod
    def _platform_match(cls: type[GenericD88], disk: D88Disk, source: ROBinary) -> bool:
        return True

    @property
    def media(self: Self) -> ROMMedia:
        '''D88 records disk density without recording the physical disk size.'''
        return ROMMedia.UNKNOWN


FORMATS: Final = (GenericD88,)
