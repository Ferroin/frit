# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CD-ROM and GD-ROM content stored in CHD files, as created by `chdman createcd`.

   CHDCD reads the track layout from CHT2, CHTR, or legacy CHCD metadata for
   CDs, and from CHGD or legacy CHGT metadata for GD-ROMs, and presents the
   disc as a frit.core.rom.cue.CUESheet. A cue sheet is synthesized
   with one BINARY FILE per track, named `trackNN.bin`, whose contents are the
   track's sector data with subcode removed, so the resulting tracks behave
   exactly like those of an equivalent bin/cue image.

   Each stored frame contains the sector data, padded to 2352 bytes, followed
   by 96 bytes of subcode. Audio is stored as big-endian samples and is
   converted to the little-endian order used by bin/cue images. Tracks are
   padded to a multiple of four frames within the CHD, following MAME.

   A stored pregap (a PGTYPE starting with `V`) is exposed as INDEX 00 when it
   uses the same sector size as its track. Otherwise, as for pregaps that are
   not stored, it is described with a PREGAP command and its data is omitted.
   POSTGAP values are carried over as POSTGAP commands. Subcode data is not
   exposed through the cue sheet.

   GD-ROM tracks may end with padding frames, which chdman adds to the last
   track of the single-density area so that the next track starts at the
   high-density area. Padding frames are not part of the track, so they are
   omitted from its data. Audio in CHDs with legacy CHGT metadata is stored as
   little-endian samples, and is not converted.

   The logical block address (LBA) of each track is the position of its INDEX
   01 on the disc, in sectors, following MAME: tracks follow each other in the
   order they are stored, including their padding frames, and pregaps that are
   not stored and postgaps add sectors between them. The synthesized cue sheet
   does not describe padding frames, so the addresses frit.core.rom.cue
   computes from it are not used.

   Reads of raw sector data that do not include any part of the P/Q parity of
   a sector, such as reads of only the user data of sectors, read the CHD
   partially, as described for CHDFile, so that parity is not regenerated. The
   checksums of such hunks are therefore not verified.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'enum',
    'frit.core.rom.chd.codec',
    'frit.core.rom.chd.file',
    'frit.core.rom.cue',
    'frit.core.types.frozen',
    'io',
    're',
    'struct',
    'sys',
    'typing',
)

import re
import struct
import sys

from dataclasses import dataclass
from enum import StrEnum, unique
from io import BytesIO
from typing import TYPE_CHECKING

from .codec import CD_FRAME_SIZE, CD_SECTOR_SIZE, CD_SUBCODE_SIZE
from .file import METADATA_CD_LEGACY, METADATA_CD_TRACK_V1, METADATA_CD_TRACK_V2, METADATA_GD_LEGACY, METADATA_GD_TRACK
from ..cue import CUESheet, CUETrackType
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from typing import Final, Self

    from .file import CHDFile
    from ..cue import CUETrack

# Number, type, subcode, frames, padding, pregap, postgap, pregap type, whether the pregap is stored, and GD-ROM padding frames.
type _RawTrack = tuple[int, CHDTrackType, str, int, int, int, int, CHDTrackType | None, bool, int]

_TRACK_PADDING: Final = 4
# Offsets of the P and Q parity within a raw sector (ECMA-130 section 14).
_PARITY_START: Final = 0x81c
_PARITY_END: Final = 0x930
_MAX_TRACKS: Final = 99
_FIELD: Final = re.compile(r'([A-Z]+):(\S+)')
_GD_TAGS: Final = frozenset((METADATA_GD_TRACK, METADATA_GD_LEGACY))
_V2_FIELDS: Final = ('PREGAP', 'PGTYPE', 'PGSUB', 'POSTGAP')


@unique
class CHDTrackType(StrEnum):
    '''CD track types as named in CHD metadata.'''
    __slots__ = ()

    MODE1 = 'MODE1'
    MODE1_RAW = 'MODE1_RAW'
    MODE2 = 'MODE2'
    MODE2_FORM1 = 'MODE2_FORM1'
    MODE2_FORM2 = 'MODE2_FORM2'
    MODE2_FORM_MIX = 'MODE2_FORM_MIX'
    MODE2_RAW = 'MODE2_RAW'
    AUDIO = 'AUDIO'

    @property
    def data_size(self: Self) -> int:
        '''Bytes of sector data stored in each frame.'''
        return _TRACK_TYPES[self][0]

    @property
    def cue_type(self: Self) -> CUETrackType:
        return _TRACK_TYPES[self][1]


_TRACK_TYPES: Final = frozendict({
    CHDTrackType.MODE1: (2048, CUETrackType.MODE1_2048),
    CHDTrackType.MODE1_RAW: (2352, CUETrackType.MODE1_2352),
    CHDTrackType.MODE2: (2336, CUETrackType.MODE2_2336),
    CHDTrackType.MODE2_FORM1: (2048, CUETrackType.MODE2_2048),
    CHDTrackType.MODE2_FORM2: (2324, CUETrackType.MODE2_2324),
    CHDTrackType.MODE2_FORM_MIX: (2336, CUETrackType.MODE2_2336),
    CHDTrackType.MODE2_RAW: (2352, CUETrackType.MODE2_2352),
    CHDTrackType.AUDIO: (2352, CUETrackType.AUDIO),
})

# Older chdman versions wrote cue-style names, which MAME still accepts.
_TYPE_ALIASES: Final = frozendict({
    'MODE1/2048': CHDTrackType.MODE1,
    'MODE1/2352': CHDTrackType.MODE1_RAW,
    'MODE2/2336': CHDTrackType.MODE2,
    'MODE2/2352': CHDTrackType.MODE2_RAW,
})

# Index order of the track and subcode types in legacy binary metadata.
_LEGACY_TYPES: Final = tuple(CHDTrackType)
_LEGACY_SUBCODES: Final = ('RW', 'RW_RAW', 'NONE')


def _track_type(name: str) -> CHDTrackType:
    try:
        return _TYPE_ALIASES.get(name) or CHDTrackType(name)
    except ValueError as exc:
        raise ValueError(f'Unknown CHD track type: {name}') from exc


@dataclass(frozen=True, slots=True, kw_only=True)
class CHDTrackInfo:
    '''Layout of a single track within a CD CHD.

       `frames` includes stored pregap frames and GD-ROM padding frames, of
       which there are `pad`. `first_frame` is the index of the track's first
       stored frame within the CHD's logical data, and `lba` is the logical
       block address of the track's INDEX 01.'''
    number: int
    track_type: CHDTrackType
    subcode: str
    frames: int
    first_frame: int
    pregap: int = 0
    pregap_type: CHDTrackType | None = None
    pregap_stored: bool = False
    postgap: int = 0
    pad: int = 0
    lba: int = 0

    @property
    def pregap_exposed(self: Self) -> bool:
        '''Whether the stored pregap is exposed as INDEX 00.'''
        return self.pregap_stored and self.pregap_type is not None and self.pregap_type.data_size == self.track_type.data_size

    @property
    def exposed_frames(self: Self) -> range:
        '''Frames, relative to the start of the track, included in its data file.'''
        skip = self.pregap if self.pregap_stored and not self.pregap_exposed else 0
        return range(skip, self.frames - self.pad)


def _parse_text(entry: bytes, tag: bytes) -> dict[str, str]:
    text = entry.split(b'\0', 1)[0].decode('ascii')
    fields = dict(_FIELD.findall(text))
    required: tuple[str, ...] = ('TRACK', 'TYPE', 'SUBTYPE', 'FRAMES')
    if tag in _GD_TAGS:
        required += ('PAD',) + _V2_FIELDS
    elif tag == METADATA_CD_TRACK_V2:
        required += _V2_FIELDS
    if any(key not in fields for key in required):
        raise ValueError('Incomplete CHD track metadata')
    return fields


def _parse_tracks(chd: CHDFile) -> tuple[tuple[CHDTrackInfo, ...], bytes]:
    '''Parse the track metadata of a CHD, returning the tracks and the tag of the metadata describing them.'''
    raw: list[_RawTrack] = []
    for tag in (METADATA_CD_TRACK_V2, METADATA_CD_TRACK_V1, METADATA_GD_TRACK, METADATA_GD_LEGACY):
        for entry in chd.find_metadata(tag):
            fields = _parse_text(entry.data, tag)
            frames = int(fields['FRAMES'])
            pregap_name = fields.get('PGTYPE', 'MODE1')
            stored = pregap_name.startswith('V')
            pregap_type = _track_type(pregap_name[1:]) if stored else None
            raw.append((
                int(fields['TRACK']), _track_type(fields['TYPE']), fields['SUBTYPE'], frames, -frames % _TRACK_PADDING,
                int(fields.get('PREGAP', 0)), int(fields.get('POSTGAP', 0)), pregap_type, stored, int(fields.get('PAD', 0)),
            ))
        if raw:
            break
    else:
        tag = METADATA_CD_LEGACY
        legacy = next(chd.find_metadata(tag), None)
        if legacy is None:
            raise ValueError('CHD does not contain CD track metadata')
        raw.extend(_parse_legacy(legacy.data))
    raw.sort(key=lambda item: item[0])
    if not raw or list(map(lambda item: item[0], raw)) != list(range(1, len(raw) + 1)) or len(raw) > _MAX_TRACKS:
        raise ValueError('CHD track numbers must be consecutive from 1')
    tracks = []
    frame = 0
    position = 0
    for number, track_type, subcode, frames, padding, pregap, postgap, pregap_type, stored, pad in raw:
        if frames <= 0 or min(pregap, postgap, pad) < 0 or (pregap if stored else 0) + pad >= frames:
            raise ValueError('Invalid CHD track length')
        if not stored:
            position += pregap
        tracks.append(CHDTrackInfo(
            number=number, track_type=track_type, subcode=subcode, frames=frames, first_frame=frame, pregap=pregap,
            pregap_type=pregap_type, pregap_stored=stored, postgap=postgap, pad=pad, lba=position + (pregap if stored else 0),
        ))
        frame += frames + padding
        position += frames + postgap
    if frame - raw[-1][4] > chd.logical_bytes // CD_FRAME_SIZE:
        raise ValueError('CHD tracks exceed the stored data')
    return tuple(tracks), tag


def _parse_legacy(data: bytes) -> list[_RawTrack]:
    '''Parse binary CHCD metadata, stored in the byte order of the machine that wrote it.'''
    count = 1 + _MAX_TRACKS * 6
    if len(data) < count * 4:
        raise ValueError('Truncated CHD track metadata')
    order = '<' if sys.byteorder == 'little' else '>'
    values = struct.unpack_from(f'{order}{count}I', data)
    if values[0] > _MAX_TRACKS:
        swapped = '>' if order == '<' else '<'
        values = struct.unpack_from(f'{swapped}{count}I', data)
    raw: list[_RawTrack] = []
    for number in range(1, values[0] + 1):
        track_type, subcode, _data_size, _subcode_size, frames, extra = values[1 + (number - 1) * 6:1 + number * 6]
        if track_type >= len(_LEGACY_TYPES) or subcode >= len(_LEGACY_SUBCODES):
            raise ValueError('Unknown CHD track type')
        raw.append((number, _LEGACY_TYPES[track_type], _LEGACY_SUBCODES[subcode], frames, extra, 0, 0, None, False, 0))
    return raw


def _needs_parity(start: int, end: int, data_size: int) -> bool:
    '''Whether the byte range from `start` to `end` of raw 2352-byte sectors includes any P/Q parity bytes.'''
    if data_size != CD_SECTOR_SIZE:
        return False
    if end - start >= data_size:
        return True
    for frame in (start // data_size, (end - 1) // data_size):
        base = frame * data_size
        if start < base + _PARITY_END and end > base + _PARITY_START:
            return True
    return False


class _TrackData:
    '''Sector or subcode data of a range of frames, presented as a ROBinary stream.

       Audio is converted to little-endian samples unless it is stored as such, as indicated by `little_endian`.'''
    __slots__ = ('_chd', '_first', '_frames', '_data_size', '_offset', '_audio', '_little_endian', '_position')

    def __init__(
        self: Self, chd: CHDFile, *, first: int, frames: int, data_size: int,
        audio: bool, little_endian: bool = False, offset: int = 0,
    ) -> None:
        self._chd = chd
        self._first = first
        self._frames = frames
        self._data_size = data_size
        self._offset = offset
        self._audio = audio
        self._little_endian = little_endian
        self._position = 0

    def read(self: Self, size: int = -1) -> bytes:
        total = self._frames * self._data_size
        end = total if size < 0 else min(total, self._position + size)
        if end <= self._position:
            return b''
        first, skip = divmod(self._position, self._data_size)
        last = -(-end // self._data_size)
        partial = self._offset == 0 and not self._audio and not _needs_parity(self._position, end, self._data_size)
        raw = self._chd.read_logical((self._first + first) * CD_FRAME_SIZE, (last - first) * CD_FRAME_SIZE, partial=partial)
        if len(raw) != (last - first) * CD_FRAME_SIZE:
            raise ValueError('Truncated CHD track data')
        view = memoryview(raw)
        data = b''.join(view[i + self._offset:i + self._offset + self._data_size] for i in range(0, len(raw), CD_FRAME_SIZE))
        if self._audio and not self._little_endian:
            swapped = bytearray(len(data))
            swapped[0::2] = data[1::2]
            swapped[1::2] = data[0::2]
            data = bytes(swapped)
        result = data[skip:skip + end - self._position]
        self._position = end
        return result

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self._position + offset
            case 2:
                position = self._frames * self._data_size + offset
            case _:
                raise ValueError('Invalid seek origin')
        if position < 0:
            raise ValueError('Negative seek position')
        self._position = position
        return position

    def tell(self: Self) -> int:
        return self._position


def _msf(frames: int) -> str:
    return f'{frames // 4500:02}:{frames // 75 % 60:02}:{frames % 75:02}'


class CHDCD:
    '''A CD or GD-ROM stored in a CHD, exposed through a synthesized CUESheet.

       Example: CHDCD(CHDFile(stream)).tracks[0].read(). Raises ValueError if
       the CHD does not contain valid CD or GD-ROM track metadata.'''
    __slots__ = ('_chd', '_tracks', '_cue_text', '_files', '_subcodes', '_name', '_sheet', '_tag')

    def __init__(self: Self, chd: CHDFile, *, name: str = 'CHD') -> None:
        self._chd = chd
        self._name = name
        self._tracks, self._tag = _parse_tracks(chd)
        lines = []
        files: dict[str, _TrackData] = {}
        subcodes: dict[int, _TrackData] = {}
        for track in self._tracks:
            file_name = f'track{track.number:02}.bin'
            exposed = track.exposed_frames
            files[file_name] = _TrackData(
                chd, first=track.first_frame + exposed.start, frames=len(exposed), data_size=track.track_type.data_size,
                audio=track.track_type is CHDTrackType.AUDIO, little_endian=self._tag == METADATA_GD_LEGACY,
            )
            if track.subcode != 'NONE':
                subcodes[track.number] = _TrackData(
                    chd, first=track.first_frame + exposed.start, frames=len(exposed), data_size=CD_SUBCODE_SIZE,
                    audio=False, offset=CD_SECTOR_SIZE,
                )
            lines += [f'FILE "{file_name}" BINARY', f'  TRACK {track.number:02} {track.track_type.cue_type}']
            if track.pregap and not track.pregap_exposed:
                lines.append(f'    PREGAP {_msf(track.pregap)}')
            if track.pregap_exposed and track.pregap:
                lines += ['    INDEX 00 00:00:00', f'    INDEX 01 {_msf(track.pregap)}']
            else:
                lines.append('    INDEX 01 00:00:00')
            if track.postgap:
                lines.append(f'    POSTGAP {_msf(track.postgap)}')
        self._cue_text = '\n'.join(lines) + '\n'
        self._files = frozendict(files)
        self._subcodes = frozendict(subcodes)
        self._sheet = CUESheet(BytesIO(self._cue_text.encode('ascii')), files=self._files, name=name)

    @property
    def chd(self: Self) -> CHDFile:
        return self._chd

    @property
    def track_info(self: Self) -> tuple[CHDTrackInfo, ...]:
        '''Track layout as recorded in the CHD metadata.'''
        return self._tracks

    @property
    def cue_text(self: Self) -> str:
        '''The synthesized cue sheet text.'''
        return self._cue_text

    @property
    def files(self: Self) -> frozendict[str, _TrackData]:
        '''Streams for the FILE names in the synthesized cue sheet.'''
        return self._files

    @property
    def subcodes(self: Self) -> frozendict[int, _TrackData]:
        '''Subcode streams for tracks with subcode data, keyed by track number.'''
        return self._subcodes

    @property
    def cue_sheet(self: Self) -> CUESheet:
        return self._sheet

    @property
    def tracks(self: Self) -> tuple[CUETrack, ...]:
        return self._sheet.tracks

    @property
    def lbas(self: Self) -> tuple[int, ...]:
        '''The logical block address of each track, in the same order as `tracks`.'''
        return tuple(track.lba for track in self._tracks)

    @property
    def gd_rom(self: Self) -> bool:
        '''Whether the CHD holds a GD-ROM rather than a CD.'''
        return self._tag in _GD_TAGS

    @property
    def name(self: Self) -> str:
        return self._name
