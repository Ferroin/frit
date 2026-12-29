# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CD-ROM and GD-ROM content stored in CHD files, as created by `chdman createcd`.

   CHDCD reads the track layout from CHT2, CHTR, or legacy CHCD metadata for
   CDs, and from CHGD or legacy CHGT metadata for GD-ROMs, and presents the
   disc as a frit.core.rom.optical.cue.CUESheet. A cue sheet is synthesized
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
   exposed through the cue sheet. The subcode data of tracks with `RW_RAW`
   subcode, which is stored in the interleaved form described for
   frit.core.rom.optical.subchannel, is attached to their tracks as their
   `subchannel`, as described for frit.core.rom.optical.cue.CUETrack.

   GD-ROM tracks may end with padding frames, which chdman adds to the last
   track of the single-density area so that the next track starts at the
   high-density area. Padding frames are not part of the track, so they are
   omitted from its data. Audio in CHDs with legacy CHGT metadata is stored as
   little-endian samples, and is not converted.

   The logical block address (LBA) of each track is the position of its INDEX
   01 on the disc, in sectors, following MAME: tracks follow each other in the
   order they are stored, including their padding frames, and pregaps that are
   not stored and postgaps add sectors between them. The synthesized cue sheet
   does not describe padding frames, so the addresses frit.core.rom.optical.cue
   computes from it are not used.

   Reads of raw sector data that do not include any part of the P/Q parity of
   a sector, such as reads of only the user data of sectors, read the CHD
   partially, as described for CHDFile, so that parity is not regenerated. The
   checksums of such hunks are therefore not verified.
'''

import re

from dataclasses import dataclass
from enum import StrEnum, unique
from typing import TYPE_CHECKING
lazy import struct
lazy import sys

lazy from io import BytesIO

from .file import (
    METADATA_CD_LEGACY,
    METADATA_CD_SESSION,
    METADATA_CD_TRACK_V1,
    METADATA_CD_TRACK_V2,
    METADATA_GD_LEGACY,
    METADATA_GD_TRACK,
    CHDError,
    MetadataEntry,
    write_chd,
)
from ..cue import HIGH_DENSITY_LBA, CUESheet, CUETrackType
from ...base import ROMFile
from ....types.file import ROFileBase
lazy from ._native import extract_frames
lazy from .codec import CD_FRAME_SIZE, CD_SECTOR_SIZE, CD_SUBCODE_SIZE
lazy from ..cue import CUETrack
lazy from ....struct import byte_order_transform

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import BinaryIO, Final, Self

    from .file import CHDFile
    from ....types.file import ROBinary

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
        raise CHDError(f'Unknown CHD track type: {name}') from exc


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
        raise CHDError('Incomplete CHD track metadata')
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
            raise CHDError('CHD does not contain CD track metadata')
        raw.extend(_parse_legacy(legacy.data))
    raw.sort(key=lambda item: item[0])
    if not raw or list(map(lambda item: item[0], raw)) != list(range(1, len(raw) + 1)) or len(raw) > _MAX_TRACKS:
        raise CHDError('CHD track numbers must be consecutive from 1')
    tracks = []
    frame = 0
    position = 0
    for number, track_type, subcode, frames, padding, pregap, postgap, pregap_type, stored, pad in raw:
        if frames <= 0 or min(pregap, postgap, pad) < 0 or (pregap if stored else 0) + pad >= frames:
            raise CHDError('Invalid CHD track length')
        if not stored:
            position += pregap
        tracks.append(CHDTrackInfo(
            number=number, track_type=track_type, subcode=subcode, frames=frames, first_frame=frame, pregap=pregap,
            pregap_type=pregap_type, pregap_stored=stored, postgap=postgap, pad=pad, lba=position + (pregap if stored else 0),
        ))
        frame += frames + padding
        position += frames + postgap
    if frame - raw[-1][4] > chd.logical_bytes // CD_FRAME_SIZE:
        raise CHDError('CHD tracks exceed the stored data')
    return tuple(tracks), tag


def _parse_legacy(data: bytes) -> list[_RawTrack]:
    '''Parse binary CHCD metadata, stored in the byte order of the machine that wrote it.'''
    count = 1 + _MAX_TRACKS * 6
    if len(data) < count * 4:
        raise CHDError('Truncated CHD track metadata')
    order = '<' if sys.byteorder == 'little' else '>'
    values = struct.unpack_from(f'{order}{count}I', data)
    if values[0] > _MAX_TRACKS:
        swapped = '>' if order == '<' else '<'
        values = struct.unpack_from(f'{swapped}{count}I', data)
    raw: list[_RawTrack] = []
    for number in range(1, values[0] + 1):
        track_type, subcode, _data_size, _subcode_size, frames, extra = values[1 + (number - 1) * 6:1 + number * 6]
        if track_type >= len(_LEGACY_TYPES) or subcode >= len(_LEGACY_SUBCODES):
            raise CHDError('Unknown CHD track type')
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
            raise CHDError('Truncated CHD track data')
        data = extract_frames(raw, frame_size=CD_FRAME_SIZE, offset=self._offset, size=self._data_size)
        if self._audio and not self._little_endian:
            # Uses frit.native.struct when it is installed, and array.byteswap() otherwise.
            data = byte_order_transform(data, (1, 0))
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
        raw_subcodes = {track.number for track in self._tracks if track.subcode == 'RW_RAW'}
        for cue_track in self._sheet.tracks:
            if cue_track.number in raw_subcodes:
                cue_track.subchannel = self._subcodes[cue_track.number]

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
    def pregaps_exposed(self: Self) -> bool:
        '''Whether the files hold every stored pregap, so that they are exactly those the image was made from.'''
        return all(track.pregap_exposed or not (track.pregap_stored and track.pregap) for track in self._tracks)

    @property
    def sheet_extension(self: Self) -> str:
        '''The extension of the sheet that such an image is made from, which it does not hold.'''
        return '.gdi' if self.gd_rom else '.cue'

    @property
    def name(self: Self) -> str:
        return self._name


def stored_tracks(chd: CHDFile, tracks: Sequence[CUETrack]) -> tuple[tuple[CHDTrackInfo, CUETrack], ...]:
    '''The tracks of a CD or GD-ROM in a CHD with all of the frames stored for them, and their layout.

       `tracks` are those of a CHDCD for `chd`. Unlike them, the returned tracks include stored pregaps and padding
       frames. The stream of a given track is reused if it already presents all of the frames.

       Raises CHDError if the CHD does not contain valid CD or GD-ROM track metadata.'''
    infos, tag = _parse_tracks(chd)
    ret = []

    for info, track in zip(infos, tracks, strict=True):
        file: ROBinary = track.file
        if len(info.exposed_frames) != info.frames:
            file = _TrackData(
                chd, first=info.first_frame, frames=info.frames, data_size=info.track_type.data_size,
                audio=info.track_type is CHDTrackType.AUDIO, little_endian=tag == METADATA_GD_LEGACY,
            )
        ret.append((info, CUETrack(
            file, start=0, size=info.frames * info.track_type.data_size, number=info.number, track_type=info.track_type.cue_type,
        )))

    return tuple(ret)


DEFAULT_CD_HUNK_SIZE: Final = 19_584
DEFAULT_CD_CODECS: Final = ('cdlz', 'cdzl', 'cdfl')

# CD-i tracks have the same layout as Mode 2 tracks of the same sector size, and are stored as such, as chdman does.
_CUE_TO_CHD_TYPE: Final = frozendict({
    CUETrackType.MODE1_2048: CHDTrackType.MODE1,
    CUETrackType.MODE1_2352: CHDTrackType.MODE1_RAW,
    CUETrackType.MODE2_2048: CHDTrackType.MODE2_FORM1,
    CUETrackType.MODE2_2324: CHDTrackType.MODE2_FORM2,
    CUETrackType.MODE2_2336: CHDTrackType.MODE2,
    CUETrackType.MODE2_2352: CHDTrackType.MODE2_RAW,
    CUETrackType.CDI_2336: CHDTrackType.MODE2,
    CUETrackType.CDI_2352: CHDTrackType.MODE2_RAW,
    CUETrackType.AUDIO: CHDTrackType.AUDIO,
    CUETrackType.CDG: CHDTrackType.AUDIO,
})


type _Segment = tuple[ROBinary, int, int, bool, bool, int, ROBinary | None]


class _CDFrameStream(ROFileBase):
    '''Sequential read-only stream of 2448-byte CHD CD frames across tracks.'''
    __slots__ = ('_segments', '_total_bytes', '_position', '_seg_idx', '_seg_offset', '_buffer')

    def __init__(self: Self, segments: Sequence[_Segment]) -> None:
        # Each segment is `(stream, data_frames, sector_size, audio, subcode, pad_frames, subchannel)` where
        # `pad_frames` includes both GD-ROM padding and 4-frame track alignment padding, and `subchannel` is None or a
        # stream of the subcode of each frame, when it is not stored in `stream` after the data of each sector.
        self._segments = tuple(segments)
        self._total_bytes = sum((segment[1] + segment[5]) * CD_FRAME_SIZE for segment in self._segments)
        self._position = 0
        self._seg_idx = 0
        self._seg_offset = 0
        self._buffer = bytearray()

    @property
    def name(self: Self) -> str:
        return 'CHD CD frames'

    @property
    def closed(self: Self) -> bool:
        return False

    def close(self: Self) -> None:
        return None

    def tell(self: Self) -> int:
        return self._position

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        if whence == 0 and offset == 0:
            self._position = 0
            self._seg_idx = 0
            self._seg_offset = 0
            self._buffer.clear()
            for segment in self._segments:
                segment[0].seek(0)
                if segment[6] is not None:
                    segment[6].seek(0)
            return 0
        raise NotImplementedError('Sequential stream only supports seek(0)')

    def read(self: Self, size: int = -1) -> bytes:
        target = self._total_bytes - self._position if size < 0 else min(size, self._total_bytes - self._position)
        while len(self._buffer) < target and self._seg_idx < len(self._segments):
            stream, data_frames, sector_size, audio, subcode, pad_frames, subchannel = self._segments[self._seg_idx]
            if self._seg_offset < data_frames:
                batch = min(64, data_frames - self._seg_offset)
                raw = stream.read(batch * sector_size)
                if len(raw) != batch * sector_size:
                    raise ValueError('Truncated CD track data')
                if audio:
                    swapped = bytearray(len(raw))
                    swapped[0::2] = raw[1::2]
                    swapped[1::2] = raw[0::2]
                    if sector_size == CD_FRAME_SIZE:
                        for start in range(CD_SECTOR_SIZE, len(raw), CD_FRAME_SIZE):
                            swapped[start:start + CD_SUBCODE_SIZE] = raw[start:start + CD_SUBCODE_SIZE]
                    raw = bytes(swapped)
                extra = b''
                if subchannel is not None:
                    extra = subchannel.read(batch * CD_SUBCODE_SIZE)
                    if len(extra) != batch * CD_SUBCODE_SIZE:
                        raise ValueError('Truncated CD subchannel data')
                pad_per_sector = CD_FRAME_SIZE - sector_size - len(extra) // batch
                if sector_size == CD_FRAME_SIZE:
                    self._buffer.extend(raw)
                else:
                    padding = bytes(pad_per_sector)
                    for number, idx in enumerate(range(0, len(raw), sector_size)):
                        split = idx + sector_size - (CD_SUBCODE_SIZE if subcode and subchannel is None else 0)
                        self._buffer.extend(raw[idx:split])
                        self._buffer.extend(padding)
                        self._buffer.extend(raw[split:idx + sector_size])
                        self._buffer.extend(extra[number * CD_SUBCODE_SIZE:(number + 1) * CD_SUBCODE_SIZE])
                self._seg_offset += batch
            elif self._seg_offset < data_frames + pad_frames:
                zero_frames = data_frames + pad_frames - self._seg_offset
                self._buffer.extend(bytes(zero_frames * CD_FRAME_SIZE))
                self._seg_offset += zero_frames
            else:
                self._seg_idx += 1
                self._seg_offset = 0
        out = bytes(self._buffer[:target])
        del self._buffer[:target]
        self._position += len(out)
        return out


def _track_source(track: CUETrack) -> ROBinary:
    if track.stored_pregap:
        count = track.stored_pregap * track.sector_size
        return ROMFile(file=track.file, start=track.start - count, size=count + track.size, name=track.name)
    return track


@dataclass(slots=True, kw_only=True)
class _TrackSpec:
    number: int
    chd_type: CHDTrackType
    subcode: str
    frames: int
    pregap: int
    pregap_stored: bool
    postgap: int
    gd_pad: int
    stream: ROBinary
    sector_size: int
    is_audio: bool
    subchannel: ROBinary | None = None


def write_cd_chd(
    output: BinaryIO,
    tracks: Sequence[CUETrack],
    lbas: Sequence[int],
    *,
    gd_rom: bool = False,
    hunk_bytes: int = DEFAULT_CD_HUNK_SIZE,
    codecs: Sequence[str] = DEFAULT_CD_CODECS,
    session_starts: Sequence[int] = (),
) -> None:
    '''Write a version 5 CD-style or GD-ROM CHD image from `tracks` and `lbas`.

       The `subchannel` of tracks without `packed_data` is stored as `RW_RAW` subcode.'''
    if hunk_bytes <= 0 or hunk_bytes % CD_FRAME_SIZE:
        raise ValueError('CD CHD hunk size must be a positive multiple of 2448 bytes')
    if not tracks or len(tracks) != len(lbas) or len(tracks) > _MAX_TRACKS:
        raise ValueError('CD CHD requires between 1 and 99 tracks')

    specs: list[_TrackSpec] = []
    end = 0
    crossed_hd = False
    for number, (track, lba) in enumerate(zip(tracks, lbas, strict=True), 1):
        if track.number != number:
            raise ValueError('CD tracks must be numbered consecutively from 1')
        if track.track_type not in _CUE_TO_CHD_TYPE or (track.track_type is CUETrackType.CDG and track.subcode_type == 'NONE'):
            raise ValueError(f'Unsupported CD track type for CHD: {track.track_type}')
        if not track.size or track.size % track.sector_size:
            raise ValueError('CD track size is not a whole number of sectors')

        chd_type = _CUE_TO_CHD_TYPE[track.track_type]
        stored = track.stored_pregap
        gap = lba - end - stored
        if gd_rom and lba >= HIGH_DENSITY_LBA and not crossed_hd:
            if not specs:
                raise ValueError('GD-ROM must have a single-density track before the high-density area')
            prev_pad = HIGH_DENSITY_LBA - end
            if prev_pad < 0:
                raise ValueError('GD-ROM single-density tracks exceed the high-density LBA')
            specs[-1].frames += prev_pad
            specs[-1].gd_pad += prev_pad
            crossed_hd = True
            gap = lba - HIGH_DENSITY_LBA - stored
        if gap < 0 or (gap and stored and not specs):
            raise ValueError('Track layout cannot be represented in CHD metadata')

        if gap and stored:
            # CHD can describe only one kind of pregap. Keep the unstored
            # interval before the stored INDEX 00 as the previous postgap.
            specs[-1].postgap += gap

        data_frames = stored + track.size // track.sector_size
        sector_size = track.sector_size
        subcode = track.subcode_type
        subchannel = None
        stream: ROBinary
        if track.packed_data is not None:
            sector_size += CD_SUBCODE_SIZE
            stream = ROMFile(file=track.packed_data, start=0, size=data_frames * sector_size, name=track.name)
        else:
            stream = _track_source(track)
            if track.subchannel is not None:
                subcode = 'RW_RAW'
                subchannel = ROMFile(file=track.subchannel, start=0, size=data_frames * CD_SUBCODE_SIZE, name=track.name)
        specs.append(_TrackSpec(
            number=number,
            chd_type=chd_type,
            subcode=subcode,
            subchannel=subchannel,
            frames=data_frames,
            pregap=stored if stored else gap,
            pregap_stored=stored > 0,
            postgap=track.postgap,
            gd_pad=0,
            stream=stream,
            sector_size=sector_size,
            is_audio=chd_type is CHDTrackType.AUDIO,
        ))
        end = lba + track.size // track.sector_size + track.postgap

    metadata: list[MetadataEntry] = []
    segments: list[_Segment] = []
    total_frames = 0
    sessions = dict(zip(session_starts, range(1, len(session_starts) + 1))) if not gd_rom and len(session_starts) > 1 else {}
    for spec in specs:
        if spec.number in sessions:
            data = f'SESSION:{sessions[spec.number]}\0'.encode('ascii')
            metadata.append(MetadataEntry(tag=METADATA_CD_SESSION, flags=1, data=data))
        pgtype = f'V{spec.chd_type}' if spec.pregap_stored else 'MODE1'
        pgsub = spec.subcode if spec.pregap_stored else 'NONE'
        if gd_rom:
            text = (
                f'TRACK:{spec.number} TYPE:{spec.chd_type} SUBTYPE:{spec.subcode} FRAMES:{spec.frames} PAD:{spec.gd_pad} '
                f'PREGAP:{spec.pregap} PGTYPE:{pgtype} PGSUB:{pgsub} POSTGAP:{spec.postgap}\0'
            )
            tag = METADATA_GD_TRACK
        else:
            text = (
                f'TRACK:{spec.number} TYPE:{spec.chd_type} SUBTYPE:{spec.subcode} FRAMES:{spec.frames} '
                f'PREGAP:{spec.pregap} PGTYPE:{pgtype} PGSUB:{pgsub} POSTGAP:{spec.postgap}\0'
            )
            tag = METADATA_CD_TRACK_V2
        metadata.append(MetadataEntry(tag=tag, flags=1, data=text.encode('ascii')))
        align_pad = -spec.frames % _TRACK_PADDING
        data_frames = spec.frames - spec.gd_pad
        segments.append((
            spec.stream, data_frames, spec.sector_size, spec.is_audio, spec.subcode != 'NONE', spec.gd_pad + align_pad, spec.subchannel,
        ))
        total_frames += spec.frames + align_pad

    write_chd(
        output,
        _CDFrameStream(segments),
        logical_bytes=total_frames * CD_FRAME_SIZE,
        hunk_bytes=hunk_bytes,
        unit_bytes=CD_FRAME_SIZE,
        codecs=codecs,
        metadata=tuple(metadata),
    )
