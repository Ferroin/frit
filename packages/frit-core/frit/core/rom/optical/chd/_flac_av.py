# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''FLAC decoding for CHD hunks using FFmpeg through PyAV.

   Requires the optional `chd` dependency group. All frames of a hunk are
   passed to FFmpeg as a single packet along with the synthesized STREAMINFO
   as codec extradata; FFmpeg decodes every frame and ignores data that
   follows them. Since FFmpeg does not report how much of the packet it
   consumed, the end of the frames is found with frit.core.rom.optical.chd._flac.locate_end()
   when the caller needs it. FFmpeg does not verify frame CRCs by default.
'''

from typing import TYPE_CHECKING
lazy import sys

lazy from array import array

lazy import av

lazy from av.error import FFmpegError

lazy from ._flac import STREAMINFO, locate_end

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


def encode(data: bytes, *, big_endian: bool) -> bytes:
    '''Encode 16-bit stereo PCM `data` as bare FLAC frames.'''
    if len(data) % 4:
        raise ValueError('FLAC PCM data must be a whole number of 16-bit stereo samples')
    if big_endian != (sys.byteorder == 'big'):
        swapped = array('h', data)
        swapped.byteswap()
        pcm = swapped.tobytes()
    else:
        pcm = data
    context = av.CodecContext.create('flac', 'w')
    context.sample_rate = 44_100
    context.layout = 'stereo'
    context.format = 's16'
    context.open()
    samples = len(pcm) // 4
    frame_size = context.frame_size or samples
    packets: list[bytes] = []
    for offset in range(0, samples, frame_size):
        count = min(frame_size, samples - offset)
        frame = av.AudioFrame(format='s16', layout='stereo', samples=count)
        frame.sample_rate = 44_100
        frame.planes[0].update(pcm[offset * 4:(offset + count) * 4])
        packets.extend(bytes(pkt) for pkt in context.encode(frame))
    packets.extend(bytes(pkt) for pkt in context.encode(None))
    return b''.join(packets)
