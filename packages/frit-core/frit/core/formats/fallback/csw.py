# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format for Compressed Square Wave (CSW) cassette images.'''

from typing import TYPE_CHECKING

from .._platform import Platform
from ..sinclair._tapes import CSW_MAGIC, csw
from ..sinclair._validated import ValidatedImage
from ...rom.base import FileSizeConstraint
from ...rom.hash import RANotSupported
from ...rom.magnetic.base import MagneticMedia
from ...types.format import PRIORITY_FALLBACK

if TYPE_CHECKING:
    from typing import Final


class GenericCSW(
    ValidatedImage,
    name='Generic CSW cassette image',
    id='unknown-csw',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({'csw'}),
    file_extensions=frozenset({'.csw'}),
    fallback=True,
    platform=Platform.UNKNOWN,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=32),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''CSW cassette images that do not match any more specific platform.'''
    __slots__ = ()

    _reader = staticmethod(csw)
    _signatures = ((0, CSW_MAGIC),)
    _allow_missing_signature = True


FORMATS: Final = (GenericCSW,)
