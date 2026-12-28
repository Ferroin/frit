# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read cdrdao TOC descriptors using caller-provided, seekable track files.

   The grammar follows cdrdao's trackdb/TocParser.g. Track data is exposed in the
   sector layouts used by the optical ROM readers, with little-endian PCM for
   audio. The original descriptor and companion files remain available separately.
   Descriptors containing a null byte are rejected before they are decoded, unless
   the encoding is one, such as UTF-16, that uses null bytes to encode ASCII text.
'''

import re
import struct

from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Self

from .cue import HIGH_DENSITY_LBA, CUETrack, CUETrackType, _Region, _reject_null_bytes
lazy from .base import ConcatenatedROMPart
lazy from .chd.codec import CD_SUBCODE_SIZE
lazy from .mds import InterleavedTrack
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ...types.file import ROBinary

_TOKEN: Final = re.compile(r'//[^\r\n]*|"(?:[^"\\\r\n]|\\[^\r\n])*"|[^\s"/{}#]+|[^\s]')
_INTEGER: Final = re.compile(r'[0-9]+')
_MSF: Final = re.compile(r'([0-9]+):([0-9]+):([0-9]+)')
_ESCAPE: Final = re.compile(r'\\([0-7]{3}|["\\])')
_SESSIONS: Final = frozenset(('CD_DA', 'CD_ROM', 'CD_ROM_XA', 'CD_I'))
_METADATA: Final = frozenset(('COPY', 'PRE_EMPHASIS', 'TWO_CHANNEL_AUDIO', 'FOUR_CHANNEL_AUDIO'))
_TRACK_TYPES: Final = frozendict({
    'AUDIO': CUETrackType.AUDIO,
    'MODE1': CUETrackType.MODE1_2048,
    'MODE1_RAW': CUETrackType.MODE1_2352,
    'MODE2': CUETrackType.MODE2_2336,
    'MODE2_RAW': CUETrackType.MODE2_2352,
    'MODE2_FORM1': CUETrackType.MODE2_2048,
    'MODE2_FORM2': CUETrackType.MODE2_2324,
    'MODE2_FORM_MIX': CUETrackType.MODE2_2336,
})
_CD_I_TYPES: Final = frozendict({
    CUETrackType.MODE2_2336: CUETrackType.CDI_2336,
    CUETrackType.MODE2_2352: CUETrackType.CDI_2352,
})
_HIGH_DENSITY: Final = '// HIGH-DENSITY AREA'


def _tokenize(text: str) -> deque[str]:
    tokens: deque[str] = deque()
    for match in _TOKEN.finditer(text):
        token = match[0]
        if not token.startswith('//'):
            tokens.append(token)
        elif token[2:].upper().split() == ['HIGH-DENSITY', 'AREA']:
            # Nonstandard marker for GD-ROM layouts, analogous to the one in Redump CUE sheets.
            tokens.append(_HIGH_DENSITY)
    return tokens


def _take(tokens: deque[str]) -> str:
    if not tokens:
        raise ValueError('Incomplete TOC statement')
    return tokens.popleft()


def _optional(tokens: deque[str], value: str) -> bool:
    if tokens and tokens[0] == value:
        tokens.popleft()
        return True
    return False


def _quoted(tokens: deque[str]) -> str:
    value = _take(tokens)
    if len(value) < 2 or value[0] != '"' or value[-1] != '"':
        raise ValueError('Expected a quoted TOC string')
    return _ESCAPE.sub(lambda match: chr(int(match[1], 8)) if match[1].isdigit() else match[1], value[1:-1])


def _skip_text(tokens: deque[str]) -> None:
    if _take(tokens) != '{':
        raise ValueError('Expected a TOC CD_TEXT block')
    depth = 1
    while depth:
        match _take(tokens):
            case '{':
                depth += 1
            case '}':
                depth -= 1


def _integer(value: str) -> int:
    if not _INTEGER.fullmatch(value):
        raise ValueError('Expected a nonnegative TOC integer')
    return int(value)


def _frames(value: str) -> int:
    match = _MSF.fullmatch(value)
    if match is None:
        raise ValueError('Expected a TOC timestamp')
    minutes, seconds, frames = map(int, match.groups())
    if seconds >= 60 or frames >= 75:
        raise ValueError('Invalid TOC timestamp')
    return (minutes * 60 + seconds) * 75 + frames


def _has_length(tokens: deque[str]) -> bool:
    return bool(tokens and tokens[0][0].isdigit())


def _length(value: str, sector_size: int, unit_size: int) -> int:
    return _frames(value) * sector_size if ':' in value else _integer(value) * unit_size


@dataclass(frozen=True, slots=True, kw_only=True)
class _Segment:
    name: str = ''
    offset: int = 0
    length: int
    swap: bool = False
    sample_offset: int = 0


@dataclass(slots=True, kw_only=True)
class _Track:
    kind: CUETrackType
    high_density: bool
    subcode_type: str = 'NONE'
    segments: list[_Segment] = field(default_factory=list)
    indexes: list[int] = field(default_factory=list)
    pregap: int | None = None
    start: int | None = None
    end: int | None = None

    @property
    def packed_sector_size(self: Self) -> int:
        size = self.kind.sector_size
        if self.subcode_type != 'NONE' and self.kind is not CUETrackType.CDG:
            size += CD_SUBCODE_SIZE
        return size


def _segment(tokens: deque[str], command: str, track: _Track) -> _Segment:
    kind = track.kind
    sector_size = track.packed_sector_size
    audio_cut = command in ('FILE', 'AUDIOFILE', 'SILENCE')
    if audio_cut and kind is not CUETrackType.AUDIO:
        raise ValueError(f'{command} requires an audio track without subchannels')
    unit_size = 4 if audio_cut else 1
    if command in ('SILENCE', 'ZERO'):
        if command == 'ZERO' and tokens and tokens[0] in _TRACK_TYPES:
            zero_mode = _TRACK_TYPES[tokens.popleft()]
            if zero_mode != kind and _CD_I_TYPES.get(zero_mode) != kind:
                if zero_mode is not CUETrackType.AUDIO or kind is not CUETrackType.CDG:
                    raise NotImplementedError('TOC ZERO changes the track mode')
        if command == 'ZERO' and tokens and tokens[0] in ('RW', 'RW_RAW') and tokens.popleft() != track.subcode_type:
            raise NotImplementedError('TOC ZERO changes the subchannel mode')
        length = _length(_take(tokens), sector_size, unit_size)
        if not length:
            raise ValueError(f'{command} requires a positive length')
        return _Segment(length=length)

    name = _quoted(tokens)
    if not name or name == '-' or '\0' in name:
        raise ValueError('TOC requires a named track file')
    swap = audio_cut and _optional(tokens, 'SWAP')
    offset = _integer(_take(tokens)) if _optional(tokens, '#') else 0
    sample_offset = _length(_take(tokens), sector_size, unit_size) if audio_cut else 0
    length = _length(tokens.popleft(), sector_size, unit_size) if _has_length(tokens) else 0
    return _Segment(name=name, offset=offset, length=length, swap=swap, sample_offset=sample_offset)


def _gap(tokens: deque[str], track: _Track, command: str) -> None:
    if command == 'PREGAP':
        if track.segments or track.pregap is not None or track.start is not None:
            raise ValueError('TOC PREGAP must precede track data and excludes START')
        track.pregap = _frames(_take(tokens))
    elif command == 'START':
        if track.pregap is not None or track.start is not None:
            raise ValueError('Duplicate TOC track start')
        track.start = _frames(tokens.popleft()) if _has_length(tokens) else -1 - len(track.segments)
    else:
        if track.end is not None:
            raise ValueError('Duplicate TOC track end')
        track.end = _frames(tokens.popleft()) if _has_length(tokens) else -1 - len(track.segments)


def _parse(text: str) -> tuple[list[_Track], int, bool]:
    tokens = _tokenize(text)
    tracks: list[_Track] = []
    session = ''
    first_number = 1
    high_density = False
    while tokens:
        command = tokens.popleft()
        if command == 'CD_TEXT':
            _skip_text(tokens)
        elif command == 'CATALOG':
            _quoted(tokens)
        elif command == _HIGH_DENSITY:
            high_density = True
        elif command == 'TRACK':
            mode = _take(tokens)
            if mode not in _TRACK_TYPES:
                raise NotImplementedError(f'Unsupported TOC track mode: {mode}')
            kind = _TRACK_TYPES[mode]
            if session == 'CD_I':
                kind = _CD_I_TYPES.get(kind, kind)
            subcode_type = 'NONE'
            if tokens and tokens[0] in ('RW', 'RW_RAW'):
                subcode_type = tokens.popleft()
                if kind is CUETrackType.AUDIO:
                    kind = CUETrackType.CDG
            tracks.append(_Track(kind=kind, high_density=high_density, subcode_type=subcode_type))
        elif not tracks:
            if command in _SESSIONS:
                session = command
            elif command == 'FIRST_TRACK_NO':
                first_number = _integer(_take(tokens))
            else:
                raise ValueError(f'Unexpected TOC header command: {command}')
        else:
            track = tracks[-1]
            if command in ('FILE', 'AUDIOFILE', 'DATAFILE', 'SILENCE', 'ZERO'):
                track.segments.append(_segment(tokens, command, track))
            elif command in ('PREGAP', 'START', 'END'):
                _gap(tokens, track, command)
            elif command == 'INDEX':
                track.indexes.append(_frames(_take(tokens)))
            elif command == 'NO':
                if _take(tokens) not in ('COPY', 'PRE_EMPHASIS'):
                    raise ValueError('Invalid TOC track flag')
            elif command == 'ISRC':
                _quoted(tokens)
            elif command == 'FIFO':
                raise NotImplementedError('TOC FIFO inputs are unsupported')
            elif command not in _METADATA:
                raise ValueError(f'Unsupported TOC track command: {command}')

    if not tracks or not 1 <= first_number <= 100 - len(tracks):
        raise ValueError('TOC requires between 1 and 99 numbered tracks')
    return tracks, first_number, high_density


def toc_file_names(file: ROBinary, /, *, encoding: str = 'utf-8-sig') -> tuple[str, ...]:
    '''Return the names of the files that a cdrdao TOC descriptor refers to, without needing the files.

       Descriptors are read as TOCSheet reads them, and raise the same exceptions if they cannot be parsed.'''
    file.seek(0)
    data = file.read()
    _reject_null_bytes(data, encoding, 'TOC sheet')
    tracks, _first_number, _high_density = _parse(data.decode(encoding))
    return tuple(dict.fromkeys(segment.name for track in tracks for segment in track.segments if segment.name))


class _ZeroBytes:
    '''Seekable zero padding with an independent cursor.'''
    __slots__ = ('size', '_position', '__weakref__')

    def __init__(self: Self, size: int) -> None:
        self.size = size
        self._position = 0

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        if not 0 <= whence <= 2:
            raise ValueError('Invalid seek origin')
        position = (0, self._position, self.size)[whence] + offset
        if position < 0:
            raise ValueError('Negative seek position')
        self._position = position
        return position

    def tell(self: Self) -> int:
        return self._position

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.size - self._position)
        count = remaining if size < 0 else min(size, remaining)
        self._position += count
        return bytes(count)


class _SwappedAudio(_Region):
    '''A bounded view swapping 16-bit PCM words, including for unaligned reads.'''
    __slots__ = ('_subchannels',)

    def __init__(self: Self, file: ROBinary, *, start: int, size: int, name: str, subchannels: bool = False) -> None:
        super().__init__(file, start=start, size=size, name=name)
        self._subchannels = subchannels

    def read(self: Self, size: int = -1) -> bytes:
        position = self.tell()
        count = max(0, self.size - position)
        if size >= 0:
            count = min(count, size)
        if not count:
            return b''
        leading = position % 2
        start = position - leading
        self.seek(start)
        data = super().read((count + leading + 1) // 2 * 2)
        swapped = bytearray(len(data))
        swapped[::2], swapped[1::2] = data[1::2], data[::2]
        if self._subchannels:
            frame_size = CUETrackType.CDG.sector_size
            audio_size = CUETrackType.AUDIO.sector_size
            for boundary in range(start // frame_size * frame_size + audio_size, start + len(data), frame_size):
                first = max(0, boundary - start)
                last = boundary + frame_size - audio_size - start
                if first < last:
                    swapped[first:last] = data[first:last]
        self.seek(position + count)
        return bytes(swapped[leading:leading + count])


def _wave_data(file: ROBinary, offset: int, limit: int) -> tuple[int, int]:
    file.seek(offset)
    header = file.read(12)
    if len(header) != 12 or header[:4] != b'RIFF' or header[8:] != b'WAVE':
        raise ValueError('Invalid TOC WAVE header')
    end = offset + 8 + int.from_bytes(header[4:8], 'little')
    limit = min(limit, end)
    pcm = False
    while file.tell() + 8 <= limit:
        kind, size = struct.unpack('<4sI', file.read(8))
        start = file.tell()
        if start + size > limit:
            raise ValueError('Truncated TOC WAVE chunk')
        if kind == b'fmt ' and size >= 16:
            pcm = struct.unpack('<HHIIHH', file.read(16)) == (1, 2, 44100, 176400, 4, 16)
        elif kind == b'data':
            if not pcm or size % 4:
                raise ValueError('TOC WAVE requires stereo 44.1 kHz 16-bit PCM')
            return start, start + size
        file.seek(start + size + size % 2)
    raise ValueError('TOC WAVE has no data chunk')


def _stream(segment: _Segment, files: Mapping[str, ROBinary], kind: CUETrackType) -> ROBinary:
    if not segment.name:
        return _ZeroBytes(segment.length)
    if kind is CUETrackType.AUDIO and segment.name.lower().endswith(('.mp3', '.ogg', '.flac')):
        raise NotImplementedError('Compressed TOC audio is unsupported')
    file = files[segment.name]
    start = segment.offset
    wave = kind is CUETrackType.AUDIO and segment.name.lower().endswith('.wav')
    with stream_lock(file):
        end = file.seek(0, 2)
        if wave:
            start, end = _wave_data(file, start, end)
        start += segment.sample_offset
    count = segment.length or (end - start)
    if count <= 0 or start + count > end or (kind is CUETrackType.AUDIO and count % 4):
        raise ValueError(f'TOC data range exceeds or is misaligned within {segment.name}')
    view = _SwappedAudio if kind is CUETrackType.AUDIO and wave == segment.swap else _Region
    return view(file, start=start, size=count, name=segment.name)


def _boundary(value: int, sizes: list[int], sector_size: int) -> int:
    if value >= 0:
        return value
    total = sum(sizes[:-1 - value])
    return (total + sector_size - 1) // sector_size


def _locate(
    spec: _Track, files: Mapping[str, ROBinary], number: int, position: int,
) -> tuple[CUETrack, int]:
    streams = [_stream(segment, files, spec.kind) for segment in spec.segments]
    sizes = [stream.seek(0, 2) for stream in streams]
    size = sum(sizes)
    sector_size = spec.kind.sector_size
    packed_size = spec.packed_sector_size
    padding = -size % packed_size
    if padding:
        streams.append(_ZeroBytes(padding))
    sectors = (size + padding) // packed_size
    start = _boundary(spec.start if spec.start is not None else 0, sizes, packed_size)
    if not start < sectors:
        raise ValueError('TOC track has no data after its start')
    indexes = tuple(spec.indexes)
    if any(left >= right for left, right in zip((0, *indexes), (*indexes, sectors - start), strict=True)):
        raise ValueError('TOC track indexes are out of order or outside the track')
    if spec.end is not None and spec.end != 0:
        # cdrdao records END as an additional index, with its following bytes still on the disc.
        end = _boundary(spec.end, sizes, packed_size)
        if spec.end >= 0:
            end -= spec.pregap or 0
        if not start < end < sectors:
            raise ValueError('TOC END is outside the track')
        indexes = tuple(sorted((*indexes, end - start)))
    if len(indexes) > 98 or len(set(indexes)) != len(indexes):
        raise ValueError('Too many or duplicate TOC track indexes')

    name = next((segment.name for segment in spec.segments if segment.name), '')
    stream_name = f'Track {number:02} with pregap'
    joined = ConcatenatedROMPart(streams, name=stream_name)
    packed_data = None
    if spec.kind is CUETrackType.CDG:
        data: ROBinary = _SwappedAudio(joined, start=0, size=joined.size, name=stream_name, subchannels=True)
    elif packed_size != sector_size:
        data = InterleavedTrack(joined, start=0, sectors=sectors, skip=CD_SUBCODE_SIZE, number=number, track_type=spec.kind)
        packed_data = joined
    else:
        data = joined
    track = CUETrack(
        data, start=start * sector_size, size=(sectors - start) * sector_size,
        number=number, track_type=spec.kind, file_name=name, stored_pregap=start, indexes=indexes,
        subcode_type=spec.subcode_type, packed_data=packed_data,
    )
    return track, position + (spec.pregap or 0) + start


class TOCSheet:
    '''Expose tracks and their index-01 LBAs from a cdrdao descriptor.

       FILE references are mapping keys. Different tracks may be read
       concurrently through their independent views of the companion files.
    '''
    __slots__ = ('tracks', 'lbas', 'gd_rom')

    def __init__(
        self: Self, file: ROBinary, *, files: Mapping[str, ROBinary], name: str = 'TOC sheet', encoding: str = 'utf-8-sig',
    ) -> None:
        with stream_lock(file):
            file.seek(0)
            data = file.read()
        _reject_null_bytes(data, encoding, f'{name}: TOC sheet')
        text = data.decode(encoding)
        specs, first_number, self.gd_rom = _parse(text)
        tracks = []
        lbas = []
        position = 0
        crossed = False
        for number, spec in enumerate(specs, first_number):
            if spec.high_density and not crossed:
                if position > HIGH_DENSITY_LBA:
                    raise ValueError(f'{name}: TOC single-density area overlaps the high-density area')
                position = HIGH_DENSITY_LBA
                crossed = True
            track, lba = _locate(spec, files, number, position)
            tracks.append(track)
            lbas.append(lba)
            position = lba + track.size // track.sector_size
        if self.gd_rom and not crossed:
            raise ValueError(f'{name}: TOC high-density marker must precede a track')
        self.tracks = tuple(tracks)
        self.lbas = tuple(lbas)
