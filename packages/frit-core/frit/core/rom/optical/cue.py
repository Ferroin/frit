# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Minimal CUE sheet reader exposing referenced files as raw bytes.

   CUESheet accepts a binary cue stream and a mapping from FILE names to seekable
   binary streams. Names are resolved verbatim, allowing callers to supply files
   from archives or memory without filesystem access. The caller owns all streams.
   Text defaults to UTF-8 (with an optional BOM); other encodings can be specified.
   Sheets containing a null byte are rejected before they are decoded, unless
   the encoding is one, such as UTF-16, that uses null bytes to encode ASCII text.

   Track data begins at INDEX 01 and ends at the next track's INDEX 00, or INDEX 01
   when INDEX 00 is absent, within the same FILE. The last track ends at EOF.
   Stored pregaps are excluded, and PREGAP/POSTGAP do not synthesize bytes. Sector
   headers, subchannels, and MOTOROLA byte order are preserved without conversion.
   AIFF, WAVE, and MP3 FILE contents are also exposed verbatim, including headers,
   and may end with a partial sector. Their timestamps use the same raw sector
   arithmetic, not decoded audio time. External CD-Text filenames are exposed
   separately. The FLAGS of each track set its control field, as described
   for CUETrack; unknown flags are ignored. Other CD-Text metadata, catalog
   numbers, ISRC, and remarks are ignored, except for the remarks marking the
   areas of a GD-ROM.
   Unknown commands and FILE types are rejected.

   Each track also has a logical block address (LBA), which is the position of
   its INDEX 01 on the disc, in sectors. LBA 0 is the start of the first FILE,
   each FILE follows the one before it, and PREGAP and POSTGAP add sectors that
   are not stored. Tracks following a `REM HIGH-DENSITY AREA` remark, as written
   by Redump and chdman for GD-ROM images, are placed in the high-density area,
   which starts at LBA 45000 with the PREGAP of its first track, if any, followed
   by INDEX 00, or INDEX 01 if that track has no INDEX 00. `REM SINGLE-DENSITY
   AREA` remarks are accepted and have no effect, since that area starts at
   LBA 0. Sessions are not recognized, so the addresses of tracks after the
   first session of a multi-session disc do not include the gaps between
   sessions.
'''

import re

from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache
from typing import TYPE_CHECKING, Final

from ..base import ROMPart
lazy from .chd._native import extract_frames
lazy from ...file import file_source
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from threading import RLock
    from typing import Self

    from ...file import FileSource
    from ...types.file import ROBinary

_FILE: Final = re.compile(r'(?:"([^"]+)"|([^\s"]+))\s+(\S+)')
_CD_TEXT_FILE: Final = re.compile(r'"([^"]+)"|([^\s"]+)')
_TIME: Final = re.compile(r'[0-9]{2}:[0-9]{2}:[0-9]{2}')
_NUMBER: Final = re.compile(r'[0-9]{1,2}')
_METADATA: Final = frozenset(('CATALOG', 'CDTEXTFILE', 'FLAGS', 'ISRC', 'PERFORMER', 'REM', 'SONGWRITER', 'TITLE'))
_HIGH_DENSITY_REMARK: Final = ('HIGH-DENSITY', 'AREA')
_SECTOR_BATCH_BYTES: Final = 0x10_0000
# Control field bits set by CUE sheet FLAGS commands, and the one marking data tracks.
_FLAGS: Final = frozendict({'PRE': 0x1, 'DCP': 0x2, '4CH': 0x8, 'SCMS': 0})
_DATA_CONTROL: Final = 0x4

# LBA of the start of the high-density area of a GD-ROM.
HIGH_DENSITY_LBA: Final = 45000


@cache
def _null_free(encoding: str) -> bool:
    '''Whether `encoding` encodes ASCII text without null bytes, so that a null byte in a text descriptor is not text.

       Encodings such as UTF-16 and UTF-32 use null bytes to encode ASCII text, and are not null-free. The result is
       cached; concurrent first calls for the same encoding may each work it out, with the same result. Raises
       LookupError for unknown encodings.'''
    return b'\0' not in 'A\n'.encode(encoding)


def _reject_null_bytes(data: bytes, encoding: str, description: str) -> None:
    '''Raise ValueError if `data`, a text descriptor of the given description to be decoded using `encoding`,
       contains a null byte and the encoding is one in which null bytes do not encode ASCII text.

       The check is skipped for other encodings, such as UTF-16, where null bytes may be part of valid text.
       Raises LookupError for unknown encodings.'''
    if _null_free(encoding) and b'\0' in data:
        raise ValueError(f'{description} contains a null byte')


class CUETrackType(StrEnum):
    '''CUE track modes; values retain the spelling used in the sheet.'''
    __slots__ = ()

    AUDIO = 'AUDIO'
    CDG = 'CDG'
    MODE1_2048 = 'MODE1/2048'
    MODE1_2352 = 'MODE1/2352'
    MODE2_2048 = 'MODE2/2048'
    MODE2_2324 = 'MODE2/2324'
    MODE2_2336 = 'MODE2/2336'
    MODE2_2352 = 'MODE2/2352'
    CDI_2336 = 'CDI/2336'
    CDI_2352 = 'CDI/2352'

    @property
    def sector_size(self: Self) -> int:
        if self is CUETrackType.AUDIO:
            return 2352
        if self is CUETrackType.CDG:
            return 2448
        return int(self.value.rsplit('/', 1)[1])


def _iter_sector_data(
    file: ROBinary, lock: RLock, *, start: int, stride: int, offset: int, size: int, position: int, count: int,
) -> Iterator[tuple[bytes, int]]:
    '''Read a logical span of sector payloads, yielding the bytes and requested length of each read.'''
    max_sectors = max(1, _SECTOR_BATCH_BYTES // stride)
    while count:
        sector, within = divmod(position, size)
        physical = start + sector * stride + offset
        sectors = min(count // size, max_sectors)
        if within == 0 and sectors > 1:
            length = (sectors - 1) * stride + size
            try:
                with lock:
                    file.seek(physical)
                    raw = file.read(length)
            except ValueError:
                # Retry sector by sector to report a failure at the same logical position as a small read.
                raw = b''
            if len(raw) == length:
                consumed = sectors * size
                if stride != size:
                    # The native extractor requires whole frames, but the last sector's trailing bytes may be absent.
                    raw = extract_frames(raw + bytes(stride - size), frame_size=stride, offset=0, size=size)
                yield raw, consumed
                position += consumed
                count -= consumed
                continue
            max_sectors = 1

        length = min(count, size - within)
        with lock:
            file.seek(physical + within)
            chunk = file.read(length)
        yield chunk, length
        position += length
        count -= length


class _Region(ROMPart):
    '''A bounded view with a cursor independent of other views of the stream.

       The stream is positioned and read while holding its frit.core.util.stream_lock(), which is shared with the other
       views of it, such as the other tracks of a file, so different views can be read from different threads.
       __weakref__ is included in __slots__ so that views can be passed to stream_lock() as the stream of other views.'''
    __slots__ = ('_file', '_lock', '_start', '_size', '_position', '_name', '__weakref__')

    def __init__(self: Self, file: ROBinary, *, start: int, size: int, name: str) -> None:
        self._file = file
        self._lock = stream_lock(file)
        self._start = start
        self._size = size
        self._position = 0
        self._name = name

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.size - self._position)
        if size >= 0:
            remaining = min(size, remaining)
        chunks = []
        with self._lock:
            while remaining:
                self._file.seek(self._start + self._position)
                chunk = self._file.read(remaining)
                if not chunk:
                    raise ValueError('Truncated CUE data')
                self._position += len(chunk)
                remaining -= len(chunk)
                chunks.append(chunk)
        return b''.join(chunks)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self._position + offset
            case 2:
                position = self.size + offset
            case _:
                raise ValueError('Invalid seek origin')
        if position < 0:
            raise ValueError('Negative seek position')
        self._position = position
        return position

    def tell(self: Self) -> int:
        return self._position

    @property
    def file(self: Self) -> ROBinary:
        '''The stream this view is a region of.'''
        return self._file

    @property
    def start(self: Self) -> int:
        '''The offset of the region in the stream.'''
        return self._start

    @property
    def name(self: Self) -> str:
        return self._name

    @property
    def size(self: Self) -> int:
        return self._size

    @property
    def data_source(self: Self) -> FileSource | None:
        '''The FileSource of the stream, as described for frit.core.file.SourcedFile, if this region covers all of it.

           Regions that do not cover the whole stream have no data source.'''
        if self._start:
            return None
        with self._lock:
            position = self._file.tell()
            try:
                end = self._file.seek(0, 2)
            finally:
                self._file.seek(position)
        return file_source(self._file) if end == self._size else None


class CUETrack(_Region):
    '''Raw track data, bounded to exclude adjacent tracks and stored pregaps.

       `file_name` is the name given by the FILE command containing the track, exactly as written in the sheet.
       `stored_pregap` and `postgap` give the lengths in sectors of stored INDEX 00 data and the unstored POSTGAP.
       `indexes` holds index positions for index 02 onward relative to index 01.
       `subcode_type` describes interleaved subchannels when the descriptor records their representation. When
       `packed_data` is set, it includes the pregap and stores subchannels immediately after each sector.
       `control` is the control field of the track recorded in its Q subchannel, as described for
       frit.core.rom.optical.subchannel, which defaults to marking data tracks as such and nothing else.
       `subchannel`, when set, holds the interleaved subchannel data of each stored sector of the track, including its
       stored pregap, that is not part of its sector data, as described for frit.core.rom.optical.subchannel.'''
    __slots__ = (
        '_number', '_track_type', '_file_name', 'stored_pregap', 'postgap', 'indexes', 'subcode_type', 'packed_data', 'control',
        'subchannel',
    )

    def __init__(
        self: Self, file: ROBinary, *, start: int, size: int, number: int, track_type: CUETrackType, file_name: str = '',
        stored_pregap: int = 0, postgap: int = 0, indexes: tuple[int, ...] = (), subcode_type: str = 'NONE',
        packed_data: ROBinary | None = None, control: int | None = None, subchannel: ROBinary | None = None,
    ) -> None:
        if start < 0 or size <= 0 or not 1 <= number <= 99:
            raise ValueError('Invalid CUE track region')
        super().__init__(file, start=start, size=size, name=f'Track {number:02}')
        self.stored_pregap = stored_pregap
        self.postgap = postgap
        self.indexes = indexes
        self.subcode_type = subcode_type
        self.packed_data = packed_data
        if control is None:
            control = 0 if track_type in (CUETrackType.AUDIO, CUETrackType.CDG) else _DATA_CONTROL
        self.control = control
        self.subchannel = subchannel
        self._number = number
        self._track_type = track_type
        self._file_name = file_name

    @property
    def number(self: Self) -> int:
        return self._number

    @property
    def track_type(self: Self) -> CUETrackType:
        return self._track_type

    @property
    def sector_size(self: Self) -> int:
        return self.track_type.sector_size

    @property
    def file_name(self: Self) -> str:
        return self._file_name


@dataclass(frozen=True, slots=True, kw_only=True)
class _Track:
    number: int
    track_type: CUETrackType
    high_density: bool = False
    # The parser populates these containers while processing subsequent commands.
    indexes: dict[int, int] = field(default_factory=dict)
    gaps: dict[str, int] = field(default_factory=dict)
    flags: set[str] = field(default_factory=set)


@dataclass(frozen=True, slots=True, kw_only=True)
class _File:
    name: str
    file_type: str
    tracks: list[_Track] = field(default_factory=list)


def _number(value: str, minimum: int) -> int:
    if _NUMBER.fullmatch(value) is None or int(value) < minimum:
        raise ValueError('Invalid CUE track or index number')
    return int(value)


def _frames(value: str) -> int:
    if _TIME.fullmatch(value) is None:
        raise ValueError('Invalid CUE timestamp')
    minutes, seconds, frames = map(int, value.split(':'))
    if seconds >= 60 or frames >= 75:
        raise ValueError('Invalid CUE timestamp')
    return (minutes * 60 + seconds) * 75 + frames


def _parse(text: str) -> tuple[tuple[_File, ...], tuple[str, ...]]:
    groups: list[_File] = []
    cd_text_files = []
    current = None
    numbers: set[int] = set()
    high_density = False
    for line_number, line in enumerate(text.splitlines(), 1):
        words = line.strip().split(None, 1)
        if not words or words[0].startswith((';', '//')):
            continue
        command = words[0].upper()
        argument = words[1] if len(words) == 2 else ''
        if command in _METADATA:
            if command == 'REM' and tuple(argument.upper().split()) == _HIGH_DENSITY_REMARK:
                high_density = True
            if command == 'CDTEXTFILE' and (match := _CD_TEXT_FILE.fullmatch(argument.rstrip())):
                cd_text_files.append(match[1] or match[2])
            if command == 'FLAGS' and current is not None:
                current.flags.update(argument.upper().split())
            continue
        try:
            if command == 'FILE':
                match = _FILE.fullmatch(argument)
                if match is None:
                    raise ValueError('Invalid FILE command')
                if match[3].upper() not in ('BINARY', 'MOTOROLA', 'AIFF', 'WAVE', 'MP3'):
                    raise NotImplementedError(f'Unsupported CUE file type: {match[3]}')
                groups.append(_File(name=match[1] or match[2], file_type=match[3].upper()))
                current = None
            elif command == 'TRACK':
                number_text, type_text = argument.split()
                number = _number(number_text, 1)
                if not groups or number in numbers:
                    raise ValueError('TRACK requires FILE and a unique number')
                current = _Track(number=number, track_type=CUETrackType(type_text.upper()), high_density=high_density)
                groups[-1].tracks.append(current)
                numbers.add(number)
            elif command == 'INDEX':
                index_text, time_text = argument.split()
                index, frames = _number(index_text, 0), _frames(time_text)
                if current is None:
                    raise ValueError('INDEX requires TRACK')
                if current.indexes and (index <= max(current.indexes) or frames < current.indexes[max(current.indexes)]):
                    raise ValueError('CUE indexes must increase in number and time')
                current.indexes[index] = frames
            elif command in ('PREGAP', 'POSTGAP'):
                if current is None:
                    raise ValueError('Gap requires TRACK')
                current.gaps[command] = _frames(argument)
            else:
                raise ValueError(f'Unsupported CUE command: {command}')
        except ValueError as exc:
            raise ValueError(f'CUE line {line_number}: {exc}') from exc
    if not groups or any(not group.tracks for group in groups):
        raise ValueError('CUE sheet requires FILE and TRACK commands')
    return tuple(groups), tuple(dict.fromkeys(cd_text_files))


def cue_file_names(file: ROBinary, /, *, encoding: str = 'utf-8-sig') -> tuple[str, ...]:
    '''Return the names of the files that a CUE sheet refers to, including CD-Text files, without needing the files.

       Sheets are read as CUESheet reads them, and raise the same exceptions if they cannot be parsed.'''
    file.seek(0)
    data = file.read()
    _reject_null_bytes(data, encoding, 'CUE sheet')
    groups, cd_text_files = _parse(data.decode(encoding))
    return tuple(dict.fromkeys((*(group.name for group in groups), *cd_text_files)))


def _control(spec: _Track) -> int:
    '''The control field of a track, from its type and FLAGS commands. Unknown flags are ignored.'''
    control = 0 if spec.track_type in (CUETrackType.AUDIO, CUETrackType.CDG) else _DATA_CONTROL
    for flag in spec.flags:
        control |= _FLAGS.get(flag, 0)
    return control


def _tracks(group: _File, source: ROBinary, position: int, high_density: bool) -> tuple[tuple[CUETrack, ...], tuple[int, ...], int]:
    '''Locate the tracks of a FILE.

       `position` is the LBA of the start of the file, and `high_density` whether an earlier track is in the
       high-density area. Returns the tracks, their LBAs, and the LBA of the end of the file.'''
    specs = sorted(group.tracks, key=lambda track: track.number)
    if any(1 not in spec.indexes for spec in specs):
        raise ValueError('Every CUE track requires INDEX 01')
    total = source.seek(0, 2)
    # Convert frame positions piecewise, since a single FILE may change sector size.
    boundaries = []
    starts = []
    lbas = []
    frame = 0
    offset = 0
    sector_size = specs[0].track_type.sector_size
    for spec in specs:
        boundary = spec.indexes.get(0, spec.indexes[1])
        if boundary < frame:
            raise ValueError('CUE track positions must increase within FILE')
        offset += (boundary - frame) * sector_size
        boundaries.append(offset)
        sector_size = spec.track_type.sector_size
        starts.append(offset + (spec.indexes[1] - boundary) * sector_size)
        frame = boundary
        # `position` remains the LBA of the start of the file, as moved by gaps that are not stored.
        if spec.high_density and not high_density:
            if position + boundary > HIGH_DENSITY_LBA:
                raise ValueError('CUE single-density area overlaps the high-density area')
            position = HIGH_DENSITY_LBA - boundary
            high_density = True
        position += spec.gaps.get('PREGAP', 0)
        lbas.append(position + spec.indexes[1])
        position += spec.gaps.get('POSTGAP', 0)
    tracks = []
    for spec, start, boundary, end in zip(specs, starts, boundaries, (*boundaries[1:], total), strict=True):
        if start >= end or end > total:
            raise ValueError('CUE track lies outside its file or overlaps another track')
        if end - start < (max(spec.indexes.values()) - spec.indexes[1]) * spec.track_type.sector_size:
            raise ValueError('CUE index lies outside its track')
        # Include pregap bytes in alignment validation, even though they are not exposed.
        if group.file_type in ('BINARY', 'MOTOROLA') and (end - boundary) % spec.track_type.sector_size:
            raise ValueError('CUE file is not aligned to track sector size')
        tracks.append(CUETrack(
            source, start=start, size=end - start, number=spec.number, track_type=spec.track_type, file_name=group.name,
            stored_pregap=(start - boundary) // spec.track_type.sector_size, postgap=spec.gaps.get('POSTGAP', 0),
            control=_control(spec),
        ))
    return tuple(tracks), tuple(lbas), position + frame + (total - boundaries[-1]) // sector_size


class CUESheet(_Region):
    '''Expose original cue bytes and a tuple of tracks sorted by track number.

       Example: CUESheet(cue_stream, files={'disc.bin': data_stream}, name='disc.cue').
       FILE names are case-sensitive mapping keys. Out-of-order TRACK declarations
       are accepted and sorted numerically; duplicate track numbers are rejected.
       `lbas` holds the LBA of each track, in the same order as `tracks`.
       `cd_text_files` holds the names of any external CD-Text files.
       `has_raw_sectors` indicates whether track sources contain raw sector data.
       Invalid sheets or source boundaries raise ValueError, missing sources raise
       KeyError, and unsupported FILE types raise NotImplementedError.
    '''
    __slots__ = ('_tracks', '_lbas', 'cd_text_files', 'has_raw_sectors')

    def __init__(self: Self, file: ROBinary, *, files: Mapping[str, ROBinary], name: str = 'CUE sheet', encoding: str = 'utf-8-sig') -> None:
        super().__init__(file, start=0, size=file.seek(0, 2), name=name)
        data = self.read()
        _reject_null_bytes(data, encoding, 'CUE sheet')
        text = data.decode(encoding)
        self.seek(0)
        groups, self.cd_text_files = _parse(text)
        self.has_raw_sectors = all(group.file_type in ('BINARY', 'MOTOROLA') for group in groups)
        located: list[tuple[CUETrack, int]] = []
        position = 0
        high_density = False
        for group in groups:
            tracks, lbas, position = _tracks(group, files[group.name], position, high_density)
            high_density = high_density or any(track.high_density for track in group.tracks)
            located.extend(zip(tracks, lbas, strict=True))
        located.sort(key=lambda item: item[0].number)
        self._tracks = tuple(track for track, _ in located)
        self._lbas = tuple(lba for _, lba in located)

    @property
    def tracks(self: Self) -> tuple[CUETrack, ...]:
        return self._tracks

    @property
    def lbas(self: Self) -> tuple[int, ...]:
        return self._lbas
