# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format for HxC MFM floppy disk images.'''

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFMHeader
from ...types.format import PRIORITY_FALLBACK

if TYPE_CHECKING:
    from typing import Final, Self

_MEDIA: Final = (
    MagneticMedia.FLOPPY_8,
    MagneticMedia.FLOPPY_525,
    MagneticMedia.FLOPPY_35,
    MagneticMedia.FLOPPY_3,
)


class GenericMFM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Generic HxC MFM floppy disk image',
    id='unknown-mfm',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({'mfm'}),
    file_extensions=frozenset({'.mfm'}),
    fallback=True,
    platform=Platform.UNKNOWN,
    media_types=_MEDIA,
    headers=(MFMHeader,),
    file_size=FileSizeConstraint(minimum=MFM_HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''HxC MFM floppy disk images without a more specific platform match.'''
    __slots__ = ()

    @property
    def media(self: Self) -> ROMMedia:
        '''HxC MFM does not reliably identify the physical disk size.'''
        return ROMMedia.UNKNOWN


FORMATS: Final = (GenericMFM,)
