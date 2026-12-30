# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format for WAVE audio files.'''

from typing import TYPE_CHECKING
lazy from struct import unpack

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.validated import ValidatedImage
from ...types.format import PRIORITY_FALLBACK

if TYPE_CHECKING:
    from typing import Final, Literal

    from ...types.file import ROBinary
    from ...types.info import InfoDict


def _wave_info(source: ROBinary, size: int) -> InfoDict:
    '''Validate RIFF or RIFX chunk extents and report the WAVE format fields.'''
    header = source.read(12)
    order: Literal['little', 'big']
    if header[:4] == b'RIFF':
        endian, order = '<', 'little'
    elif header[:4] == b'RIFX':
        endian, order = '>', 'big'
    else:
        raise ValueError('Unsupported WAVE container')
    limit = 8 + int.from_bytes(header[4:8], order)
    if header[8:] != b'WAVE' or not 12 <= limit <= size:
        raise ValueError('Invalid WAVE header or RIFF size')

    info: InfoDict = {}
    has_data = False
    while source.tell() < limit:
        if limit - source.tell() < 8:
            raise ValueError('Truncated WAVE chunk header')
        kind, length = unpack(f'{endian}4sI', source.read(8))
        end = source.tell() + length + (length & 1)
        if end > limit:
            raise ValueError('Truncated WAVE chunk')
        if kind == b'fmt ' and not info:
            if length < 16:
                raise ValueError('Truncated WAVE format chunk')
            codec, channels, rate, _, alignment, width = unpack(f'{endian}HHIIHH', source.read(16))
            if not codec or not channels or not rate or not alignment:
                raise ValueError('Invalid WAVE format fields')
            info = {'audio_format': codec, 'channels': channels, 'sample_rate': rate, 'sample_width': width}
        elif kind == b'data':
            has_data = True
        source.seek(end)

    if not info or not has_data:
        raise ValueError('WAVE format or audio data chunk is missing')
    return info


class GenericWAV(
    ValidatedImage,
    name='Generic WAV audio file',
    id='unknown-wav',
    aliases=frozenset({'wav'}),
    file_extensions=frozenset({'.wav'}),
    priority=PRIORITY_FALLBACK,
    fallback=True,
    platform=Platform.UNKNOWN,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=12),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''WAVE audio without a more specific platform match.'''
    __slots__ = ()

    _reader = staticmethod(_wave_info)
    _signatures = ((8, b'WAVE'),)
    _allow_missing_signature = True


FORMATS: Final = (GenericWAV,)
