# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format for TeleDisk (TD0) floppy disk images.'''

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.magnetic.base import MagneticMedia
from ...rom.magnetic.disk.td0 import td0_info
from ...rom.validated import ValidatedImage
from ...types.format import PRIORITY_FALLBACK

if TYPE_CHECKING:
    from typing import Final, Self

_MEDIA: Final = (
    MagneticMedia.FLOPPY_8,
    MagneticMedia.FLOPPY_525,
    MagneticMedia.FLOPPY_35,
    MagneticMedia.FLOPPY_3,
)


class GenericTD0(
    ValidatedImage,
    name='Generic TeleDisk floppy disk image',
    id='unknown-td0',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({'td0'}),
    file_extensions=frozenset({'.td0'}),
    fallback=True,
    platform=Platform.UNKNOWN,
    media_types=_MEDIA,
    file_size=FileSizeConstraint(minimum=13),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''TeleDisk (TD0) floppy disk images without a more specific platform match.'''
    __slots__ = ()

    _reader = staticmethod(td0_info)
    _signatures = ((0, b'TD'), (0, b'td'))
    _allow_missing_signature = True

    @property
    def media(self: Self) -> ROMMedia:
        '''TeleDisk drive types do not uniquely determine physical media for all platforms.'''
        return ROMMedia.UNKNOWN


FORMATS: Final = (GenericTD0,)
