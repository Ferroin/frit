# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CD subchannel data, and the SBI files that record Q subchannel data differing from that implied by the TOC.

   Each sector of a CD carries 96 bytes of subchannel data, holding 96 bits of
   each of the eight subchannels P through W. This module calls the form used
   by MAME CHD `RW_RAW` tracks and by CDG tracks of CUE sheets, which holds one
   bit of every subchannel in each byte with P in the most significant bit,
   the interleaved form, and the form used by CloneCD SUB files, which holds
   the 12 bytes of subchannel P, then those of Q, and so on through W, the
   channel form.

   The Q subchannel of a sector in the program area holds, as specified by
   ECMA-130 section 22.3, a byte holding the control field of its track in
   its high four bits and an ADR of 1 in its low four bits, followed by the
   track number, the index number, the time relative to INDEX 01 of the track
   as minutes, seconds, and frames, a zero byte, the absolute time of the
   sector as minutes, seconds, and frames, and a CRC. Numbers are BCD-coded,
   and the CRC is the CRC-16 of the first ten bytes with the polynomial
   x^16 + x^12 + x^5 + 1, inverted, with its most significant byte first. The
   absolute time of a sector is its LBA plus 150, and its relative time
   counts up from INDEX 01 and down to it before it. Synthesized subchannels
   hold these Q subchannel frames, have the P subchannel set in sectors before
   INDEX 01 of a track, and have no data in subchannels R through W.

   An SBI file, as written by psxt001z and read by Mednafen and DuckStation,
   starts with the four bytes `SBI\\0` and is followed by entries of three
   BCD-coded bytes holding the absolute time of a sector as minutes, seconds,
   and frames, one byte holding the type of the entry, and data. Entries of
   type 1 hold the first ten bytes of the Q subchannel of the sector, which
   replace the synthesized ones; as Mednafen and DuckStation do, the CRC of a
   replaced frame is the inverse of its correct CRC, so that it never matches.
   Entries of types 2 and 3, which hold three bytes of time instead, are not
   supported.
'''

import binascii
import io

from typing import TYPE_CHECKING, Final

lazy from .gcwii import BlockStream
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from .cue import CUETrack
    from ...types.file import ROBinary

SUBCHANNEL_SIZE: Final = 96
SBI_MAGIC: Final = b'SBI\0'
# The number of sectors converted at once.
_BLOCK_SECTORS: Final = 64
_CHANNEL_SIZE: Final = 12
_Q_DATA_SIZE: Final = 10
_ADR_POSITION: Final = 1
_LEAD_IN_FRAMES: Final = 150
_MAX_FRAMES: Final = 100 * 4500
_SBI_ENTRY_TYPE: Final = 1
_SBI_ENTRY_SIZE: Final = 3 + 1 + _Q_DATA_SIZE
_SBI_TIME_TYPES: Final = (2, 3)
# The number of sectors of the program area searched for Q subchannel frames recording the control field of a track.
_CONTROL_SCAN_SECTORS: Final = 75
# Control field bits, as used in CUE sheet FLAGS commands.
CONTROL_PRE: Final = 0x1
CONTROL_DCP: Final = 0x2
CONTROL_DATA: Final = 0x4
CONTROL_4CH: Final = 0x8

# _TO_INTERLEAVED[channel * 8 + bit] maps a byte of the channel to the value its bit (counting from the most
# significant) contributes to the byte of the interleaved form holding it.
_TO_INTERLEAVED: Final = tuple(
    bytes(((value >> (7 - bit)) & 1) << (7 - channel) for value in range(256)) for channel in range(8) for bit in range(8)
)
# _TO_CHANNEL[channel * 8 + bit] maps a byte of the interleaved form to the value its bit of the channel contributes
# to the byte of the channel form holding it, which holds that bit at position `bit` counting from the most
# significant.
_TO_CHANNEL: Final = tuple(
    bytes(((value >> (7 - channel)) & 1) << (7 - bit) for value in range(256)) for channel in range(8) for bit in range(8)
)


def _or_all(parts: Iterator[bytes], size: int) -> bytes:
    '''Combine byte strings of `size` bytes with bitwise OR.'''
    result = 0
    for part in parts:
        result |= int.from_bytes(part)
    return result.to_bytes(size)


def channels_to_interleaved(data: bytes) -> bytes:
    '''Convert whole sectors of subchannel data from the channel form to the interleaved form.'''
    sectors = len(data) // SUBCHANNEL_SIZE
    data = data[:sectors * SUBCHANNEL_SIZE]
    size = sectors * _CHANNEL_SIZE
    channels = []
    for channel in range(8):
        gathered = bytearray(size)
        for index in range(_CHANNEL_SIZE):
            gathered[index::_CHANNEL_SIZE] = data[channel * _CHANNEL_SIZE + index::SUBCHANNEL_SIZE]
        channels.append(bytes(gathered))
    result = bytearray(sectors * SUBCHANNEL_SIZE)
    for bit in range(8):
        result[bit::8] = _or_all((channels[channel].translate(_TO_INTERLEAVED[channel * 8 + bit]) for channel in range(8)), size)
    return bytes(result)


def interleaved_channel(data: bytes, channel: int) -> bytes:
    '''Return the 12 bytes of the given subchannel (0 for P through 7 for W) of each whole sector of interleaved data.'''
    data = data[:len(data) // SUBCHANNEL_SIZE * SUBCHANNEL_SIZE]
    return _or_all((data[bit::8].translate(_TO_CHANNEL[channel * 8 + bit]) for bit in range(8)), len(data) // 8)


def _bcd(value: int) -> int:
    return (value // 10) << 4 | value % 10


def _msf(frames: int) -> bytes:
    if not 0 <= frames < _MAX_FRAMES:
        raise ValueError('Sector address exceeds the range of a CD timestamp')
    return bytes((_bcd(frames // 4500), _bcd(frames // 75 % 60), _bcd(frames % 75)))


def _from_bcd(value: int) -> int:
    high, low = divmod(value, 16)
    if high > 9 or low > 9:
        raise ValueError('Invalid BCD number')
    return high * 10 + low


def q_crc(data: bytes) -> bytes:
    '''The CRC of the first ten bytes of a Q subchannel frame, as stored after them.'''
    return (binascii.crc_hqx(data, 0) ^ 0xFFFF).to_bytes(2)


def q_frame(*, control: int, track: int, index: int, relative: int, absolute: int) -> bytes:
    '''Return the 12-byte Q subchannel frame of a sector in the program area.

       `relative` is the distance in sectors from INDEX 01 of the track, and `absolute` the LBA of the sector.'''
    data = bytes((control << 4 | _ADR_POSITION, _bcd(track), _bcd(index))) + _msf(abs(relative)) + b'\0'
    data += _msf(absolute + _LEAD_IN_FRAMES)
    return data + q_crc(data)


def _sector_index(track: CUETrack, sector: int) -> int:
    '''The index number of the given sector of a track, counted from the start of its stored pregap.'''
    position = sector - track.stored_pregap
    if position < 0:
        return 0
    return 1 + sum(1 for offset in track.indexes if offset <= position)


def track_q_frames(track: CUETrack, lba: int, first: int, count: int, *, control: int | None = None) -> Iterator[bytes]:
    '''Yield the Q subchannel frames implied by the TOC for `count` sectors of a track starting at sector `first`.

       Sectors are counted from the start of the stored pregap, and `lba` is the LBA of INDEX 01 of the track.
       `control` is the control field used, which defaults to that of the track.'''
    control = track.control if control is None else control
    for sector in range(first, first + count):
        relative = sector - track.stored_pregap
        yield q_frame(
            control=control, track=track.number, index=_sector_index(track, sector), relative=relative, absolute=lba + relative,
        )


def track_sectors(track: CUETrack) -> int:
    '''The number of sectors of a track that are stored, including its stored pregap.'''
    return track.stored_pregap + track.size // track.sector_size


def synthesize_subchannel(track: CUETrack, lba: int, replacements: Mapping[int, bytes] = frozendict()) -> ROBinary:
    '''Return a stream of the interleaved subchannel data of the stored sectors of a track, synthesized from the TOC.

       `lba` is the LBA of INDEX 01 of the track. `replacements` maps LBAs to the first ten bytes of the Q subchannel
       frames of those sectors, which replace the synthesized ones as described for this module.'''
    sectors = track_sectors(track)

    def read_block(block: int) -> bytes:
        first = block * _BLOCK_SECTORS
        count = min(_BLOCK_SECTORS, sectors - first)
        frames = []
        for sector, frame in enumerate(track_q_frames(track, lba, first, count), first):
            address = lba + sector - track.stored_pregap
            if address in replacements:
                data = replacements[address]
                frame = data + bytes(value ^ 0xFF for value in q_crc(data))
            fill = b'\xff' if sector < track.stored_pregap else b'\0'
            frames.append(fill * _CHANNEL_SIZE + frame + bytes(SUBCHANNEL_SIZE - 2 * _CHANNEL_SIZE))
        return channels_to_interleaved(b''.join(frames))

    return BlockStream(sectors * SUBCHANNEL_SIZE, _BLOCK_SECTORS * SUBCHANNEL_SIZE, read_block)


def channel_subchannel(file: ROBinary, *, first: int, sectors: int) -> ROBinary:
    '''Return a stream of the interleaved subchannel data of `sectors` sectors of a file in the channel form, such as a
       CloneCD SUB file, starting at sector `first`.

       The file is read while holding its frit.core.util.stream_lock(). Reads beyond the end of the file raise
       ValueError.'''
    lock = stream_lock(file)

    def read_block(block: int) -> bytes:
        count = min(_BLOCK_SECTORS, sectors - block * _BLOCK_SECTORS)
        with lock:
            file.seek((first + block * _BLOCK_SECTORS) * SUBCHANNEL_SIZE)
            data = file.read(count * SUBCHANNEL_SIZE)
        if len(data) != count * SUBCHANNEL_SIZE:
            raise ValueError('Truncated subchannel data')
        return channels_to_interleaved(data)

    return BlockStream(sectors * SUBCHANNEL_SIZE, _BLOCK_SECTORS * SUBCHANNEL_SIZE, read_block)


def interleaved_subchannel(file: ROBinary, *, start: int, sectors: int, sector_size: int) -> ROBinary:
    '''Return a stream of the interleaved subchannel data stored after each of `sectors` sectors of `sector_size`
       bytes of a file, such as an MDS/MDF or NRG image, starting at offset `start`.

       The file is read while holding its frit.core.util.stream_lock(). Reads beyond the end of the file raise
       ValueError.'''
    lock = stream_lock(file)
    stride = sector_size + SUBCHANNEL_SIZE

    def read_block(block: int) -> bytes:
        count = min(_BLOCK_SECTORS, sectors - block * _BLOCK_SECTORS)
        with lock:
            file.seek(start + block * _BLOCK_SECTORS * stride)
            data = file.read(count * stride)
        if len(data) != count * stride:
            raise ValueError('Truncated subchannel data')
        return b''.join(data[offset + sector_size:offset + stride] for offset in range(0, len(data), stride))

    return BlockStream(sectors * SUBCHANNEL_SIZE, _BLOCK_SECTORS * SUBCHANNEL_SIZE, read_block)


def _read_subchannel(subchannel: ROBinary, first: int, count: int) -> bytes:
    '''Read `count` sectors of an interleaved subchannel stream starting at sector `first`, holding its stream lock.'''
    with stream_lock(subchannel):
        subchannel.seek(first * SUBCHANNEL_SIZE)
        data = subchannel.read(count * SUBCHANNEL_SIZE)
    if len(data) != count * SUBCHANNEL_SIZE:
        raise ValueError('Truncated subchannel data')
    return data


def recorded_control(track: CUETrack) -> int | None:
    '''The control field recorded in the subchannel data of a track, or None if it records none.

       The control field is read from the first Q subchannel frame with an ADR of 1 and a correct CRC among the
       first sectors of the track from INDEX 01.'''
    if track.subchannel is None:
        return None
    count = min(_CONTROL_SCAN_SECTORS, track.size // track.sector_size)
    q = interleaved_channel(_read_subchannel(track.subchannel, track.stored_pregap, count), 1)
    for offset in range(0, len(q), _CHANNEL_SIZE):
        frame = q[offset:offset + _CHANNEL_SIZE]
        if frame[0] & 0x0F == _ADR_POSITION and q_crc(frame[:_Q_DATA_SIZE]) == frame[_Q_DATA_SIZE:]:
            return frame[0] >> 4
    return None


def q_differences(track: CUETrack, lba: int, *, control: int | None = None) -> Iterator[tuple[int, bytes]]:
    '''Yield the LBA and the first ten bytes of each Q subchannel frame with an ADR of 1 recorded in the subchannel data
       of a track whose first ten bytes differ from those implied by the TOC.

       Frames with other ADR values, such as those holding a media catalog number or ISRC, cannot be recorded in an
       SBI file, and are skipped. `lba` is the LBA of INDEX 01 of the track, and `control` is the control field used
       for the frames implied by the TOC, which defaults to that of the track.'''
    if track.subchannel is None:
        return
    sectors = track_sectors(track)
    for first in range(0, sectors, _BLOCK_SECTORS):
        count = min(_BLOCK_SECTORS, sectors - first)
        q = interleaved_channel(_read_subchannel(track.subchannel, first, count), 1)
        for sector, expected in enumerate(track_q_frames(track, lba, first, count, control=control), first):
            offset = (sector - first) * _CHANNEL_SIZE
            frame = q[offset:offset + _Q_DATA_SIZE]
            if frame[0] & 0x0F == _ADR_POSITION and frame != expected[:_Q_DATA_SIZE]:
                yield lba + sector - track.stored_pregap, frame


def parse_sbi(file: ROBinary) -> frozendict[int, bytes]:
    '''Parse an SBI file, returning a mapping of LBAs to the first ten bytes of the Q subchannel frames of those sectors.

       Raises ValueError if the file is not a valid SBI file, and NotImplementedError if it holds entries of types 2
       or 3.'''
    file.seek(0)
    data = file.read()
    if data[:len(SBI_MAGIC)] != SBI_MAGIC:
        raise ValueError('File is not an SBI file')
    entries = {}
    position = len(SBI_MAGIC)
    while position < len(data):
        if position + 4 > len(data):
            raise ValueError('Truncated SBI entry')
        minutes, seconds, frames = map(_from_bcd, data[position:position + 3])
        if seconds >= 60 or frames >= 75:
            raise ValueError('Invalid SBI timestamp')
        kind = data[position + 3]
        if kind in _SBI_TIME_TYPES:
            raise NotImplementedError(f'SBI entries of type {kind} are not supported')
        if kind != _SBI_ENTRY_TYPE:
            raise ValueError(f'Invalid SBI entry type {kind}')
        if position + _SBI_ENTRY_SIZE > len(data):
            raise ValueError('Truncated SBI entry')
        address = (minutes * 60 + seconds) * 75 + frames - _LEAD_IN_FRAMES
        if address in entries:
            raise ValueError('SBI file holds several entries for one sector')
        entries[address] = data[position + 4:position + _SBI_ENTRY_SIZE]
        position += _SBI_ENTRY_SIZE
    return frozendict(entries)


def sbi_data(entries: Mapping[int, bytes]) -> bytes:
    '''Return the contents of an SBI file holding entries of type 1 for the given LBAs, sorted by LBA.'''
    stream = io.BytesIO()
    stream.write(SBI_MAGIC)
    for address in sorted(entries):
        stream.write(_msf(address + _LEAD_IN_FRAMES) + bytes((_SBI_ENTRY_TYPE,)) + entries[address])
    return stream.getvalue()
