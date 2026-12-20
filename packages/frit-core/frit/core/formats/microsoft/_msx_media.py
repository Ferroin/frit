# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Decoders for MSX XSA and FDI disks and PCM cassette recordings.'''

from typing import TYPE_CHECKING, cast
lazy import wave

lazy from struct import iter_unpack

from ._cas import BLOCK_HEADER

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from typing import BinaryIO, Final, Self

    from ...types.file import ROBinary
    from ...types.info import InfoDict

XSA_MAGIC: Final = b'PCK\x08'
_FDI_LENGTHS: Final = (128, 256, 512, 1024, 4096)
_DISTANCE_BITS: Final[tuple[int, ...]] = (0, 0, 0, *range(13))
_DISTANCE_BASES: Final[tuple[int, ...]] = tuple(1 + sum(1 << bits for bits in _DISTANCE_BITS[:i]) for i in range(16))


class _XSAInput:
    '''Read interleaved LSB-first control bytes and literal bytes from an XSA stream.'''

    __slots__ = ('_source', '_control', '_remaining', '_counts', '_children', '_matches')

    def __init__(self: Self, source: ROBinary) -> None:
        self._source = source
        self._control = 0
        self._remaining = 0
        self._counts = [0] * 16
        self._children: list[tuple[int, int]] = []
        self._matches = 0
        self._rebuild_tree()

    def byte(self: Self) -> int:
        value = self._source.read(1)
        if not value:
            raise ValueError('Truncated XSA stream')
        return value[0]

    def bits(self: Self, count: int) -> int:
        value = 0
        for _ in range(count):
            if not self._remaining:
                self._control = self.byte()
                self._remaining = 8
            value = (value << 1) | (self._control & 1)
            self._control >>= 1
            self._remaining -= 1
        return value

    def length(self: Self) -> int:
        for length in range(2, 5):
            if not self.bits(1):
                return length
        width = 2
        while width < 7 and self.bits(1):
            width += 1
        return (1 << width) + self.bits(width) + 1

    def distance(self: Self) -> int:
        symbol = 30
        while symbol >= 16:
            symbol = self._children[symbol - 16][self.bits(1)]
        width = _DISTANCE_BITS[symbol]
        if width >= 8:
            low = self.byte()
            extra = low + (self.bits(width - 8) << 8)
        else:
            extra = self.bits(width)
        self._counts[symbol] += 1
        self._matches += 1
        if self._matches == 128:
            self._rebuild_tree()
        return _DISTANCE_BASES[symbol] + extra

    def _rebuild_tree(self: Self) -> None:
        # XSA resolves equal weights in node creation order, including internal nodes.
        self._counts = [count // 2 for count in self._counts]
        weights = {i: count + 1 for i, count in enumerate(self._counts)}
        self._children.clear()
        for node in range(16, 31):
            first, second = sorted(weights, key=lambda index: (weights[index], index))[:2]
            weights[node] = weights.pop(first) + weights.pop(second)
            self._children.append((first, second))
        self._matches = 0


def xsa(source: ROBinary) -> tuple[bytes, InfoDict]:
    '''Expand an XSA disk image, validating its declared output length.'''
    header = source.read(12)
    if len(header) != 12 or header[:4] != XSA_MAGIC:
        raise ValueError('Invalid XSA header')
    size = int.from_bytes(header[4:8], 'little')
    if not 0 < size <= 0x200000:
        raise ValueError('Invalid XSA disk size')
    stream = _XSAInput(source)
    name = bytearray()
    while (character := stream.byte()) != 0:
        if len(name) == 255:
            raise ValueError('XSA filename is too long')
        name.append(character)

    disk = bytearray()
    while True:
        if not stream.bits(1):
            if len(disk) == size:
                raise ValueError('XSA stream exceeds its declared output length')
            disk.append(stream.byte())
            continue
        length = stream.length()
        if length == 255:
            break
        distance = stream.distance()
        if distance > len(disk) or len(disk) + length > size:
            raise ValueError('Invalid XSA back-reference')
        for _ in range(length):
            disk.append(disk[-distance])
    if len(disk) != size:
        raise ValueError('XSA stream ended before its declared output length')
    disk.extend(bytes(-size % 512))
    return bytes(disk), {'original_filename': name.decode('latin-1'), 'uncompressed_size': size}


def fdi(source: ROBinary, size: int) -> tuple[bytes, InfoDict]:
    '''Read fMSX FDI sectors in cylinder, side, and sector-ID order.'''
    header = source.read(14)
    if len(header) != 14 or header[:3] != b'FDI' or header[3] > 1:
        raise ValueError('Invalid FDI header')
    cylinders, sides, description, data_start, extra = (
        int.from_bytes(header[offset:offset + 2], 'little') for offset in range(4, 14, 2)
    )
    directory = 14 + extra
    end = description or data_start
    if not cylinders or not sides or not directory + cylinders * sides * 7 <= end <= data_start <= size:
        raise ValueError('Invalid FDI geometry or offsets')

    source.seek(directory)
    disk = bytearray()
    sector_count = 0
    for _ in range(cylinders * sides):
        track = source.read(7)
        if len(track) != 7 or source.tell() + track[6] * 7 > end:
            raise ValueError('Truncated FDI track directory')
        track_start = data_start + int.from_bytes(track[:4], 'little')
        records = sorted(iter_unpack('<BBBBBH', source.read(track[6] * 7)), key=lambda record: record[2])
        next_track = source.tell()
        for _cylinder_id, _head_id, _sector_id, size_code, _flags, offset in records:
            if size_code >= len(_FDI_LENGTHS):
                raise ValueError('Unsupported fMSX FDI sector size code')
            length = _FDI_LENGTHS[size_code]
            sector_start = track_start + offset
            if sector_start + length > size:
                raise ValueError('FDI sector extends past the image')
            source.seek(sector_start)
            disk.extend(source.read(length))
        source.seek(next_track)
        sector_count += len(records)
    if not sector_count:
        raise ValueError('FDI image contains no sectors')

    text = ''
    if description:
        source.seek(description)
        text = source.read(data_start - description).split(b'\0', 1)[0].decode('latin-1')
    return bytes(disk), {
        'tracks': cylinders, 'sides': sides, 'sectors': sector_count, 'description': text,
        'write_protected': bool(header[3]),
    }


def _pulses(audio: wave.Wave_read, channel: int) -> Iterator[int]:
    '''Yield lengths between threshold crossings, ignoring low-level noise near zero.'''
    width = audio.getsampwidth()
    stride = width * audio.getnchannels()
    threshold = 1 << (width * 8 - 6)
    previous_sign = silence = length = 0
    gap = audio.getframerate() // 1000
    while frames := audio.readframes(16384):
        if len(frames) % stride:
            raise ValueError('Truncated WAV frame')
        for offset in range(channel * width, len(frames), stride):
            sample = frames[offset:offset + width]
            value = sample[0] - 128 if width == 1 else int.from_bytes(sample, 'little', signed=True)
            sign = (value > threshold) - (value < -threshold)
            if not sign:
                silence += 1
                if silence == gap and previous_sign:
                    yield length - silence + 1
                    yield 0
                    previous_sign = 0
            else:
                silence = 0
            if sign and sign != previous_sign:
                if previous_sign:
                    yield length
                previous_sign = sign
                length = 0
            length += 1
    if previous_sign:
        yield length


def _bit(first: int, pulses: Iterator[int], short: float) -> int:
    '''Decode two long or four short half-waves into one bit.'''
    high = first < short * 1.5
    target = short if high else short * 2
    for length in (first, *(next(pulses, 0) for _ in range(3 if high else 1))):
        if not target * 0.58 <= length <= target * 1.42:
            raise ValueError('Invalid MSX cassette pulse')
    return int(high)


def _cassette_blocks_from_pulses(pulses: Iterator[int], rate: int) -> Iterator[tuple[int, bytes]]:
    leader_count = leader_total = baud = 0
    block = bytearray()
    for pulse in pulses:
        if not baud:
            leader_baud = 2400 if pulse < rate / 6400 else 1200
            expected = rate / (leader_baud * 4)
            short = leader_total / leader_count if leader_count else 0
            if leader_count >= 256 and short * 1.55 <= pulse <= short * 2.65:
                baud = 2400 if short < rate / 6400 else 1200
            elif expected * 0.66 <= pulse <= expected * 1.34:
                if abs(pulse - short) > expected * 0.5:
                    leader_count = leader_total = 0
                leader_count += 1
                leader_total += pulse
                continue
            else:
                leader_count = leader_total = 0
                continue

        short = leader_total / leader_count
        try:
            if _bit(pulse, pulses, short):
                raise ValueError('Invalid MSX cassette start bit')
            value = sum(_bit(next(pulses, 0), pulses, short) << bit for bit in range(8))
            stop = _bit(next(pulses, 0), pulses, short) + _bit(next(pulses, 0), pulses, short)
            if stop != 2:
                raise ValueError('Invalid MSX cassette stop bit')
        except ValueError:
            if block:
                yield baud, bytes(block)
            block.clear()
            leader_count = leader_total = baud = 0
        else:
            block.append(value)
    if block:
        yield baud, bytes(block)


def _cassette_blocks(audio: wave.Wave_read, channel: int) -> Iterator[tuple[int, bytes]]:
    return _cassette_blocks_from_pulses(_pulses(audio, channel), audio.getframerate())


def cassette_from_pulses(pulses: Iterable[int], rate: int) -> tuple[bytes, tuple[int, ...]]:
    '''Decode standard 1200- and 2400-baud MSX BIOS cassette blocks from half-wave pulse lengths.'''
    if rate < 16000:
        raise ValueError('CSW sample rate is too low for MSX cassette detection')
    output = bytearray()
    rates: set[int] = set()
    for baud, block in _cassette_blocks_from_pulses(iter(pulses), rate):
        output.extend(bytes(-len(output) % 8))
        output.extend(BLOCK_HEADER)
        output.extend(block)
        rates.add(baud)
    if not output:
        raise ValueError('No MSX cassette blocks found')
    return bytes(output), tuple(sorted(rates))


def cassette(source: ROBinary) -> tuple[bytes, InfoDict]:
    '''Decode standard 1200- and 2400-baud BIOS cassette blocks from PCM WAV.'''
    try:
        # For a caller-owned stream, wave only uses the read/seek/tell protocol.
        with wave.open(cast('BinaryIO', source), 'rb') as audio:
            rate = audio.getframerate()
            if rate < 16000:
                raise ValueError('WAV sample rate is too low for MSX cassette detection')
            for channel in range(audio.getnchannels()):
                audio.rewind()
                output = bytearray()
                rates = set()
                for baud, block in _cassette_blocks(audio, channel):
                    output.extend(bytes(-len(output) % 8))
                    output.extend(BLOCK_HEADER)
                    output.extend(block)
                    rates.add(baud)
                if output:
                    return bytes(output), {
                        'sample_rate': rate, 'sample_width': audio.getsampwidth() * 8,
                        'channels': audio.getnchannels(), 'baud_rates': tuple(sorted(rates)),
                    }
    except (wave.Error, EOFError) as exc:
        raise ValueError('Invalid PCM WAV cassette') from exc
    raise ValueError('No MSX cassette blocks found')
