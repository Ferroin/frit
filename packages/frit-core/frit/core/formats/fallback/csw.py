# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format for Compressed Square Wave (CSW) cassette images.'''

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import FileSizeConstraint
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.magnetic.base import MagneticMedia
from ...rom.magnetic.tape.csw import CSW_MAGIC, csw
from ...rom.validated import ValidatedImage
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
    lr_crc=LibRetroCRC,
):
    '''CSW cassette images that do not match any more specific platform.'''
    __slots__ = ()

    _reader = staticmethod(csw)
    _signatures = ((0, CSW_MAGIC),)
    _allow_missing_signature = True


FORMATS: Final = (GenericCSW,)
