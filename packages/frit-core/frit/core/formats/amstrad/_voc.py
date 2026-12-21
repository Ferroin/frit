# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Identify Amstrad CPC firmware cassette records in PCM VOC audio.'''

from typing import TYPE_CHECKING
lazy from binascii import crc_hqx
lazy from struct import unpack

from ...rom.magnetic.tape.voc import voc_blocks

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from ...types.file import ROBinary

type _PCM = tuple[int, int, int]  # Sample rate, bytes per sample, channels.


def _pcm_chunks(source: ROBinary, start: int, end: int, channel: int) -> Iterator[tuple[_PCM, bytes] | None]:
    '''Yield interleaved integer PCM, with gaps for silence and unsupported audio.'''
    pcm: _PCM | None = None
    extended: tuple[int, int, int] | None = None
    for tag, length in voc_blocks(source, start, end):
        match tag:
            case 8:
                divisor, codec, mode = unpack('<HBB', source.read(4))
                channels = mode + 1
                extended = (256_000_000 // ((65536 - divisor) * channels), channels, codec)
                continue
            case 1:
                divisor, codec = source.read(2)
                rate, channels, codec = extended or (1_000_000 // (256 - divisor), 1, codec)
                extended = None
                pcm = (rate, 1, channels) if codec == 0 else None
                length -= 2
            case 9:
                rate, bits, channels, codec, _ = unpack('<IBBHI', source.read(12))
                pcm = (rate, bits // 8, channels) if (bits, codec) in ((8, 0), (16, 4)) else None
                length -= 12
            case 2:
                if pcm is None:
                    yield None
                    continue
            case 3 | 6 | 7:
                yield None
                continue
            case _:
                continue

        if pcm is None or pcm[0] < 8000 or pcm[2] not in (1, 2) or channel >= pcm[2]:
            yield None
            continue
        stride = pcm[1] * pcm[2]
        if length % stride:
            raise ValueError('Partial PCM frame in VOC audio block')
        while length:
            count = min(length, 16384)
            data = source.read(count)
            if len(data) != count:
                raise ValueError('Truncated VOC audio block')
            yield pcm, data
            length -= count


def _half_waves(chunks: Iterator[tuple[_PCM, bytes] | None], channel: int) -> Iterator[int]:
    '''Measure samples between polarity changes, retaining timing across continuation blocks.'''
    previous_pcm = None
    sign = length = silence = 0
    for chunk in chunks:
        pcm = chunk[0] if chunk is not None else None
        if pcm != previous_pcm:
            if sign:
                yield length
            yield 0
            sign = length = silence = 0
            previous_pcm = pcm
        if chunk is None:
            continue
        (rate, width, channels), samples = chunk
        stride = width * channels
        threshold = 1 << (width * 8 - 6)
        for offset in range(width * channel, len(samples), stride):
            value = samples[offset] - 128 if width == 1 else int.from_bytes(samples[offset:offset + width], 'little', signed=True)
            polarity = (value > threshold) - (value < -threshold)
            if polarity:
                silence = 0
                if polarity != sign:
                    if sign:
                        yield length
                    sign = polarity
                    length = 0
            else:
                silence += 1
                if sign and silence == rate // 500:
                    yield length - silence + 1
                    yield 0
                    sign = 0
            length += 1
    if sign:
        yield length


def _bit(first: int, second: int, leader: float) -> int:
    '''Decode a CPC bit consisting of two half-waves of the same length.'''
    if leader * 0.30 <= first <= leader * 0.70 and leader * 0.30 <= second <= leader * 0.70:
        return 0
    if leader * 0.73 <= first <= leader * 1.30 and leader * 0.73 <= second <= leader * 1.30:
        return 1
    raise ValueError('Invalid CPC cassette pulse')


def _record(pulses: Iterator[int], leader: float, first: int) -> bool:
    '''Check the zero start bit, the firmware sync byte, and the first segment CRC.'''
    def read_byte() -> int:
        value = 0
        for _ in range(8):
            value = (value << 1) | _bit(next(pulses, 0), next(pulses, 0), leader)
        return value

    try:
        if _bit(first, next(pulses, 0), leader) or read_byte() not in (0x2c, 0x16):
            return False
        data = bytes(read_byte() for _ in range(256))
        return ((read_byte() << 8) | read_byte()) == (crc_hqx(data, 0xffff) ^ 0xffff)
    except ValueError:
        return False


def _has_record(pulses: Iterator[int]) -> bool:
    '''Find a steady leader and use it to calibrate the following record.'''
    count = total = 0
    for pulse in pulses:
        if pulse:
            leader = total / count if count else pulse
            if leader * 0.75 <= pulse <= leader * 1.25:
                count += 1
                total += pulse
                continue
            if count >= 256 and leader * 0.30 <= pulse <= leader * 0.70 and _record(pulses, leader, pulse):
                return True
        count = total = 0
    return False


def has_cpc_pulses(pulses: Iterable[int]) -> bool:
    '''Identify a CPC firmware cassette record in a stream of half-wave pulse lengths.'''
    return _has_record(iter(pulses))


def has_cpc_record(source: ROBinary, start: int, end: int) -> bool:
    '''Identify a firmware record on either channel of a VOC audio stream.'''
    return any(_has_record(_half_waves(_pcm_chunks(source, start, end, channel), channel)) for channel in (0, 1))
