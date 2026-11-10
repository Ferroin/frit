# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''FLAC decoding for CHD hunks using FFmpeg through PyAV.

   Requires the optional `chd` dependency group. All frames of a hunk are
   passed to FFmpeg as a single packet along with the synthesized STREAMINFO
   as codec extradata; FFmpeg decodes every frame and ignores data that
   follows them. Since FFmpeg does not report how much of the packet it
   consumed, the end of the frames is found with frit.core.rom.chd._flac.locate_end()
   when the caller needs it. FFmpeg does not verify frame CRCs by default.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'array',
    'av',
    'av.error',
    'frit.core.rom.chd._flac',
    'sys',
    'typing',
)

import sys

from array import array
from typing import TYPE_CHECKING

import av

from av.error import FFmpegError

from ._flac import STREAMINFO, locate_end

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

NAME: Final = 'PyAV'


def decode(data: bytes, samples: int, *, big_endian: bool, trailer: Callable[[bytes], bool] | None = None) -> tuple[bytes, int]:
    '''Decode `samples` interleaved 16-bit stereo sample pairs.

       Returns the PCM data and the number of bytes used by the FLAC frames.
       Without a `trailer` to validate the data following the frames, all of
       `data` is assumed to be FLAC frames.'''
    context = av.CodecContext.create('flac', 'r')
    context.extradata = STREAMINFO
    try:
        frames = context.decode(av.Packet(data)) + context.decode(None)
    except FFmpegError as exc:
        raise ValueError(f'Corrupt FLAC data: {exc}') from exc
    output = bytearray()
    for frame in frames:
        if frame.format.name != 's16' or frame.layout.nb_channels != 2:
            raise ValueError('CHD FLAC data must be 16-bit stereo')
        output += memoryview(frame.planes[0])[:frame.samples * 4]
    if len(output) != samples * 4:
        raise ValueError('FLAC data does not match hunk size')
    if big_endian != (sys.byteorder == 'big'):
        swapped = array('h', output)
        swapped.byteswap()
        output = bytearray(swapped.tobytes())
    consumed = len(data) if trailer is None else locate_end(data, list(map(lambda frame: frame.samples, frames)), trailer)
    return bytes(output), consumed
