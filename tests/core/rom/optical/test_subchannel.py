# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.optical.subchannel

   The Q subchannel frames expected here follow ECMA-130 section 22.3: a control/ADR byte, the BCD-coded track number,
   index number, relative time, a zero byte, and absolute time (the LBA plus 150 sectors), and a CRC-16 with the
   polynomial x^16 + x^12 + x^5 + 1 over those ten bytes, stored inverted with its most significant byte first. The
   CRC is computed bit by bit from that definition rather than with the implementation under test. The interleaved form
   is the one read from a disc, with one bit of each of the subchannels P through W in each byte, P in the most
   significant bit; the channel form is the one used by CloneCD SUB files, with the 12 bytes of each subchannel in turn.
   SBI files follow the format read by Mednafen and DuckStation and written by psxt001z: the magic `SBI\\0`, then entries
   of a BCD-coded absolute time, a type byte, and for type 1 the first ten bytes of the Q subchannel frame; both
   emulators invert the CRC of replaced frames.'''

import io
import random

from typing import TYPE_CHECKING

import pytest

from frit.core.rom.optical.cue import CUETrack, CUETrackType
from frit.core.rom.optical.subchannel import (
    SBI_MAGIC,
    SUBCHANNEL_SIZE,
    channel_subchannel,
    channels_to_interleaved,
    interleaved_channel,
    interleaved_subchannel,
    parse_sbi,
    q_crc,
    q_differences,
    q_frame,
    recorded_control,
    sbi_data,
    synthesize_subchannel,
)

if TYPE_CHECKING:
    from typing import Final

    from frit.core.types.file import ROBinary

_SECTOR: Final = 2352


def _crc(data: bytes) -> bytes:
    '''CRC-16 with the polynomial x^16 + x^12 + x^5 + 1 and no initial value, inverted, as ECMA-130 specifies.'''
    value = 0
    for byte in data:
        for bit in range(7, -1, -1):
            feedback = ((value >> 15) & 1) ^ ((byte >> bit) & 1)
            value = (value << 1) & 0xFFFF
            if feedback:
                value ^= 0x1021
    return (value ^ 0xFFFF).to_bytes(2, 'big')


def _interleave(channels: bytes) -> bytes:
    '''Interleave one sector of channel-form subchannel data bit by bit.'''
    result = bytearray(SUBCHANNEL_SIZE)
    for index in range(SUBCHANNEL_SIZE):
        for channel in range(8):
            bit = (channels[channel * 12 + index // 8] >> (7 - index % 8)) & 1
            result[index] |= bit << (7 - channel)
    return bytes(result)


def _track(sectors: int, *, pregap: int = 0, indexes: tuple[int, ...] = (), track_type: CUETrackType = CUETrackType.MODE1_2352,
           number: int = 1, control: int | None = None, subchannel: bytes | None = None) -> CUETrack:
    data = io.BytesIO(bytes((pregap + sectors) * _SECTOR))
    return CUETrack(
        data, start=pregap * _SECTOR, size=sectors * _SECTOR, number=number, track_type=track_type, stored_pregap=pregap,
        indexes=indexes, control=control, subchannel=None if subchannel is None else io.BytesIO(subchannel),
    )


def _q(stream: ROBinary, sectors: int) -> list[bytes]:
    q = interleaved_channel(stream.read(sectors * SUBCHANNEL_SIZE), 1)
    return [q[i:i + 12] for i in range(0, len(q), 12)]


def test_q_frame() -> None:
    '''Q subchannel frames MUST hold BCD-coded positions and the inverted CRC defined by ECMA-130.'''
    frame = q_frame(control=4, track=12, index=1, relative=4500 * 3 + 75 * 25 + 74, absolute=0)
    assert frame[:10] == bytes((0x41, 0x12, 0x01, 0x03, 0x25, 0x74, 0x00, 0x00, 0x02, 0x00))
    assert frame[10:] == _crc(frame[:10]) == q_crc(frame[:10])
    # Before INDEX 01, the relative time counts down to it.
    assert q_frame(control=0, track=1, index=0, relative=-2, absolute=98)[:10] == bytes((1, 1, 0, 0, 0, 2, 0, 0, 3, 0x23))

    with pytest.raises(ValueError, match='range'):
        q_frame(control=0, track=1, index=1, relative=0, absolute=-151)


def test_interleaving() -> None:
    '''Conversion from the channel form MUST place bit N of each subchannel in byte N, and be reversible per channel.'''
    rng = random.Random(1)
    channels = bytes(rng.randrange(256) for _ in range(SUBCHANNEL_SIZE * 3))
    interleaved = channels_to_interleaved(channels + b'\xff')

    assert interleaved == b''.join(_interleave(channels[i:i + SUBCHANNEL_SIZE]) for i in range(0, len(channels), SUBCHANNEL_SIZE))
    for channel in range(8):
        assert interleaved_channel(interleaved + b'\xff', channel) == b''.join(
            channels[i + channel * 12:i + channel * 12 + 12] for i in range(0, len(channels), SUBCHANNEL_SIZE)
        )


def test_synthesize_subchannel() -> None:
    '''Synthesized subchannels MUST hold the TOC's Q frames, set P only before INDEX 01, and apply SBI replacements.'''
    replaced = bytes(range(1, 11))
    track = _track(70, pregap=2, indexes=(3,), number=2)
    stream = synthesize_subchannel(track, 100, {101: replaced, 5000: replaced})
    assert stream.seek(0, 2) == 72 * SUBCHANNEL_SIZE
    stream.seek(0)

    frames = _q(stream, 72)
    assert frames[0] == q_frame(control=4, track=2, index=0, relative=-2, absolute=98)
    assert frames[2] == q_frame(control=4, track=2, index=1, relative=0, absolute=100)
    assert frames[3] == replaced + bytes(value ^ 0xFF for value in _crc(replaced))
    assert frames[5] == q_frame(control=4, track=2, index=2, relative=3, absolute=103)
    assert frames[71] == q_frame(control=4, track=2, index=2, relative=69, absolute=169)

    stream.seek(0)
    data = stream.read()
    p = interleaved_channel(data, 0)
    assert p == b'\xff' * 24 + bytes(70 * 12)
    assert all(interleaved_channel(data, channel) == bytes(72 * 12) for channel in range(2, 8))


def test_channel_subchannel() -> None:
    '''Channel-form files MUST be read from the given sector, and truncated files MUST raise ValueError.'''
    rng = random.Random(2)
    channels = bytes(rng.randrange(256) for _ in range(SUBCHANNEL_SIZE * 3))
    stream = channel_subchannel(io.BytesIO(channels), first=1, sectors=2)
    assert stream.read() == channels_to_interleaved(channels[SUBCHANNEL_SIZE:])

    with pytest.raises(ValueError, match='Truncated'):
        channel_subchannel(io.BytesIO(channels), first=2, sectors=2).read()


def test_interleaved_subchannel() -> None:
    '''Subchannel data stored after each sector MUST be read without the sector data; truncation MUST raise ValueError.'''
    stored = b'h' + (b'd' * 4 + b's' * SUBCHANNEL_SIZE + b'D' * 4 + b'S' * SUBCHANNEL_SIZE)
    stream = interleaved_subchannel(io.BytesIO(stored), start=1, sectors=2, sector_size=4)
    assert stream.read() == b's' * SUBCHANNEL_SIZE + b'S' * SUBCHANNEL_SIZE

    with pytest.raises(ValueError, match='Truncated'):
        interleaved_subchannel(io.BytesIO(stored[:-1]), start=1, sectors=2, sector_size=4).read()


def test_recorded_control() -> None:
    '''The control field MUST come from the first Q frame with ADR 1 and a correct CRC.'''
    assert recorded_control(_track(2)) is None

    good = q_frame(control=0xA, track=1, index=1, relative=1, absolute=1)
    bad_crc = q_frame(control=0x2, track=1, index=1, relative=0, absolute=0)[:10] + b'\0\0'
    catalog = bytes((0x82,)) + bytes(9)
    catalog += _crc(catalog)

    def sector(frame: bytes) -> bytes:
        return _interleave(bytes(12) + frame + bytes(72))

    track = _track(3, track_type=CUETrackType.AUDIO, subchannel=sector(catalog) + sector(bad_crc) + sector(good))
    assert track.control == 0
    assert recorded_control(track) == 0xA

    track = _track(1, track_type=CUETrackType.AUDIO, subchannel=sector(bad_crc))
    assert recorded_control(track) is None

    track = _track(1, subchannel=b'')
    with pytest.raises(ValueError, match='Truncated'):
        recorded_control(track)


def test_q_differences() -> None:
    '''Q frames with ADR 1 that differ from the TOC MUST be reported by LBA; other ADR values MUST be skipped.'''
    assert not list(q_differences(_track(1), 0))

    track = _track(70, pregap=1)
    expected = synthesize_subchannel(track, 10, {12: bytes((0x41,)) + bytes(9)}).read()
    catalog = bytes((0x42,)) + bytes(11)
    data = bytearray(expected)
    data[5 * SUBCHANNEL_SIZE:6 * SUBCHANNEL_SIZE] = _interleave(bytes(12) + catalog + bytes(72))
    track.subchannel = io.BytesIO(bytes(data))

    assert list(q_differences(track, 10)) == [(12, bytes((0x41,)) + bytes(9))]
    assert len(list(q_differences(track, 10, control=0))) == 70


def test_sbi_roundtrip() -> None:
    '''SBI files MUST hold type 1 entries sorted by absolute time, and parse back to the same entries.'''
    entries = {4500 * 2 + 7 - 150: bytes(range(10)), 0: bytes(range(10, 20))}
    data = sbi_data(entries)
    assert data == SBI_MAGIC + bytes((0, 2, 0, 1)) + bytes(range(10, 20)) + bytes((2, 0, 7, 1)) + bytes(range(10))
    assert parse_sbi(io.BytesIO(data)) == entries


@pytest.mark.parametrize(('data', 'error', 'match'), (
    (b'SBJ\0', ValueError, 'not an SBI'),
    (SBI_MAGIC + b'\0\0', ValueError, 'Truncated'),
    (SBI_MAGIC + bytes((0, 2, 0, 1, 0)), ValueError, 'Truncated'),
    (SBI_MAGIC + bytes((0, 2, 0x1A, 1)) + bytes(10), ValueError, 'BCD'),
    (SBI_MAGIC + bytes((0, 0x60, 0, 1)) + bytes(10), ValueError, 'timestamp'),
    (SBI_MAGIC + bytes((0, 0, 0x75, 1)) + bytes(10), ValueError, 'timestamp'),
    (SBI_MAGIC + bytes((0, 2, 0, 2, 0, 0, 0)), NotImplementedError, 'type 2'),
    (SBI_MAGIC + bytes((0, 2, 0, 3, 0, 0, 0)), NotImplementedError, 'type 3'),
    (SBI_MAGIC + bytes((0, 2, 0, 4)) + bytes(10), ValueError, 'type 4'),
    (SBI_MAGIC + (bytes((0, 2, 0, 1)) + bytes(10)) * 2, ValueError, 'several'),
))
def test_parse_sbi_invalid(data: bytes, error: type[Exception], match: str) -> None:
    '''Invalid SBI files MUST raise ValueError, and unsupported entry types NotImplementedError.'''
    with pytest.raises(error, match=match):
        parse_sbi(io.BytesIO(data))
