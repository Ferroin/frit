# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format for TZX cassette images.'''

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import FileSizeConstraint
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.magnetic.base import MagneticMedia
from ...rom.magnetic.tape.tzx import TZX_MAGIC, tzx
from ...rom.validated import ValidatedImage
from ...types.format import PRIORITY_FALLBACK

if TYPE_CHECKING:
    from typing import Final


class GenericTZX(
    ValidatedImage,
    name='Generic TZX tape dump',
    id='unknown-tzx',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({'tzx'}),
    file_extensions=frozenset({'.tzx'}),
    fallback=True,
    platform=Platform.UNKNOWN,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=10),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''TZX cassette images that do not match any more specific platform.'''
    __slots__ = ()

    _reader = staticmethod(tzx)
    _signatures = ((0, TZX_MAGIC),)
    _allow_missing_signature = True


FORMATS: Final = (GenericTZX,)
