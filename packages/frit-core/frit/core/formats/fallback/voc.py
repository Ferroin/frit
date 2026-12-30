# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format for Creative Voice File audio.'''

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.exceptions import BadHeader
from ...rom.magnetic.tape.voc import VOC_HEADER_SIZE, VOCHeader, voc_blocks
from ...rom.validated import ValidatedImage
from ...types.format import PRIORITY_FALLBACK

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary
    from ...types.info import InfoDict


def _voc_info(source: ROBinary, size: int) -> InfoDict:
    '''Validate the VOC header and count its framed audio and control blocks.'''
    try:
        header = VOCHeader(source)
    except BadHeader as exc:
        raise ValueError(str(exc)) from exc
    return {
        'version': header.version,
        'data_offset': header.data_offset,
        'blocks': sum(1 for _ in voc_blocks(source, header.data_offset, size)),
    }


class GenericVOC(
    ValidatedImage,
    name='Generic VOC audio file',
    id='unknown-voc',
    aliases=frozenset({'voc'}),
    file_extensions=frozenset({'.voc'}),
    priority=PRIORITY_FALLBACK,
    fallback=True,
    platform=Platform.UNKNOWN,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=VOC_HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Creative Voice File audio without a more specific platform match.'''
    __slots__ = ()

    _reader = staticmethod(_voc_info)
    _signatures = ((0, b'Creative Voice File\x1a'),)
    _allow_missing_signature = True


FORMATS: Final = (GenericVOC,)
