# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read Nero Burning ROM CD and DVD track layouts.'''

import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final
lazy from itertools import accumulate

from .cue import CUETrack, CUETrackType
lazy from .mds import InterleavedTrack
lazy from .subchannel import interleaved_subchannel
lazy from ..base import ROMFile
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from ...types.file import ROBinary

# See libMirage's image-nrg parser and Aaru.Images/Nero/Read.cs.
_FOOTER64: Final = struct.Struct('>4sQ')
_FOOTER32: Final = struct.Struct('>4sI')
_CHUNK: Final = struct.Struct('>4sI')
_DAO: Final = frozendict({b'DAOI': struct.Struct('>12xHB3xIII'), b'DAOX': struct.Struct('>12xHB3xQQQ')})
_TAO: Final = frozendict({b'TINF': struct.Struct('>III'), b'ETNF': struct.Struct('>IIIi4x'), b'ETN2': struct.Struct('>QQIi8x')})
_CUE: Final = (b'CUES', b'CUEX')
_UINT: Final = struct.Struct('>I')
_MAX_TRACKS: Final = 99
_MAX_CUE_SIZE: Final = 0x2_0000
_CD: Final = 0x0401
_DVD: Final = 0x000c_021c
_SUBCODE: Final = 96
_LEAD_IN: Final = 150
_CD_I: Final = 0x10

_MODES: Final = frozendict({
    0x00: (CUETrackType.MODE1_2048, 0),
    0x02: (CUETrackType.MODE2_2048, 0),
    0x03: (CUETrackType.MODE2_2336, 0),
    0x05: (CUETrackType.MODE1_2352, 0),
    0x06: (CUETrackType.MODE2_2352, 0),
    0x07: (CUETrackType.AUDIO, 0),
    0x08: (CUETrackType.AUDIO, 0),
    0x0f: (CUETrackType.MODE1_2352, _SUBCODE),
    0x10: (CUETrackType.AUDIO, _SUBCODE),
    0x11: (CUETrackType.MODE2_2352, _SUBCODE),
    0x20: (CUETrackType.MODE2_2336, 0),
})
_CDI_TYPES: Final = frozendict({
    CUETrackType.MODE2_2336: CUETrackType.CDI_2336,
    CUETrackType.MODE2_2352: CUETrackType.CDI_2352,
})


@dataclass(frozen=True, kw_only=True, slots=True)
class NRGImage:
    '''Bounded program tracks, their INDEX 01 addresses, and the first track of each session.'''

    tracks: tuple[CUETrack, ...]
    lbas: tuple[int, ...]
    session_starts: tuple[int, ...]
    dvd: bool


@dataclass(frozen=True, kw_only=True, slots=True)
class _Track:
    pregap: int
    start: int
    end: int
    kind: CUETrackType
    subcode: int
    lba: int | None = None
    tao: bytes = b''


def _track_mode(mode: int, size: int | None = None) -> tuple[CUETrackType, int]:
    # Some writers label a full raw sector with the corresponding cooked mode.
    if size == 2352:
        mode = {0x00: 0x05, 0x02: 0x06, 0x03: 0x06}.get(mode, mode)
    if mode not in _MODES:
        raise ValueError(f'Unsupported NRG track mode {mode:#x}')
    kind, subcode = _MODES[mode]
    if size is not None and size != kind.sector_size + subcode:
        raise ValueError('NRG sector size does not match its track mode')
    return kind, subcode


def _dao(chunk: bytes, record: struct.Struct) -> tuple[_Track, ...]:
    if len(chunk) < 22 or (len(chunk) - 22) % record.size:
        raise ValueError('Invalid NRG DAO chunk size')
    tracks = []
    for stride, mode, pregap, start, end in record.iter_unpack(chunk[22:]):
        kind, subcode = _track_mode(mode, stride)
        if chunk[18] == _CD_I:
            kind = _CDI_TYPES.get(kind, kind)
        tracks.append(_Track(pregap=pregap, start=start, end=end, kind=kind, subcode=subcode))
    return tuple(tracks)


def _tao(chunk: bytes, key: bytes) -> tuple[_Track, ...]:
    record = _TAO[key]
    if len(chunk) % record.size:
        raise ValueError('Invalid NRG TAO chunk size')
    tracks = []
    for start, length, mode, *addresses in record.iter_unpack(chunk):
        kind, subcode = _track_mode(mode)
        lba = addresses[0] if addresses else None
        tracks.append(_Track(pregap=start, start=start, end=start + length, kind=kind, subcode=subcode, lba=lba, tao=key))
    return tuple(tracks)


def _bcd(value: int) -> int:
    high, low = divmod(value, 16)
    if high > 9 or low > 9:
        raise ValueError('Invalid BCD address in NRG cue')
    return high * 10 + low


def _indexes(chunk: bytes, *, old: bool) -> Iterator[tuple[int, int, int]]:
    if len(chunk) % 8:
        raise ValueError('Invalid NRG cue chunk size')
    for offset in range(0, len(chunk), 8):
        _, track, index, _, *address = chunk[offset:offset + 8]
        if track in (0, 0xaa):
            continue
        if old:
            _, minute, second, frame = address
            lba = (_bcd(minute) * 60 + _bcd(second)) * 75 + _bcd(frame) - _LEAD_IN
        else:
            lba = int.from_bytes(bytes(address), 'big', signed=True)
        yield _bcd(track), _bcd(index), lba


def _metadata(file: ROBinary) -> tuple[int, list[_Track], dict[int, dict[int, int]], tuple[int, ...], int | None]:
    chunks: list[int] = []
    tracks: list[_Track] = []
    indexes: dict[int, dict[int, int]] = {}
    sessions: list[int] = []
    medium = None
    size = file.seek(0, 2)
    if size < _FOOTER32.size:
        raise ValueError('Missing NRG footer')
    footer_size = min(size, _FOOTER64.size)
    file.seek(size - footer_size)
    footer = file.read(footer_size)
    if len(footer) == _FOOTER64.size and footer.startswith(b'NER5'):
        _, start = _FOOTER64.unpack(footer)
        limit = size - _FOOTER64.size
    elif len(footer) == footer_size and footer[-_FOOTER32.size:].startswith(b'NERO'):
        _, start = _FOOTER32.unpack(footer[-_FOOTER32.size:])
        limit = size - _FOOTER32.size
    else:
        raise ValueError('Missing NRG footer')

    position = start
    while position + _CHUNK.size <= limit:
        file.seek(position)
        header = file.read(_CHUNK.size)
        if len(header) != _CHUNK.size:
            break
        key, length = _CHUNK.unpack(header)
        position += _CHUNK.size + length
        if position > limit:
            break
        if key == b'END!':
            if length or position != limit:
                break
            return start, tracks, indexes, tuple(sessions or chunks), medium
        if key not in (*_DAO, *_TAO, *_CUE, b'SINF', b'MTYP'):
            continue
        if not 0 < length <= _MAX_CUE_SIZE:
            raise ValueError('Invalid NRG metadata chunk size')
        payload = file.read(length)
        if len(payload) != length:
            break
        if key in _DAO or key in _TAO:
            group = _dao(payload, _DAO[key]) if key in _DAO else _tao(payload, key)
            if not group or len(tracks) + len(group) > _MAX_TRACKS:
                raise ValueError('Invalid NRG track count')
            chunks.append(len(group))
            tracks.extend(group)
        elif key in _CUE:
            for track, index, lba in _indexes(payload, old=key == b'CUES'):
                points = indexes.setdefault(track, {})
                if index in points:
                    raise ValueError('Duplicate NRG cue index')
                points[index] = lba
        else:
            if length != _UINT.size:
                raise ValueError('Invalid NRG medium or session chunk size')
            value, = _UINT.unpack(payload)
            if key == b'SINF':
                sessions.append(value)
            else:
                medium = value
    raise ValueError('Missing or invalid NRG end chunk')


def _is_dvd(medium: int | None, specs: Sequence[_Track], *, cd_limit: int) -> bool:
    if medium:
        if medium & _CD:
            return False
        if medium & _DVD:
            return True
        raise ValueError('NRG medium is neither CD nor DVD')
    # Without MTYP a short 2048-byte data image cannot be distinguished from a CD.
    return len(specs) == 1 and specs[0].kind is CUETrackType.MODE1_2048 and specs[0].end - specs[0].start > cd_limit


def read_nrg(file: ROBinary, *, name: str, cd_limit: int, dvd_limit: int) -> NRGImage:
    '''Load NRG tracks and validate the metadata and extents before exposing any data.'''
    with stream_lock(file):
        position = file.tell()
        try:
            limit, specs, cues, sessions, medium = _metadata(file)
        finally:
            file.seek(position)
    if not sessions or not all(sessions) or sum(sessions) != len(specs) or any(number > len(specs) for number in cues):
        raise ValueError('Invalid NRG session or cue track count')
    dvd = _is_dvd(medium, specs, cd_limit=cd_limit)
    if dvd and (sessions != (1,) or specs[0].kind is not CUETrackType.MODE1_2048 or specs[0].end - specs[0].start > dvd_limit):
        raise ValueError('NRG DVD must hold one 2048-byte data track within DVD capacity')

    session_starts = tuple(accumulate((1, *sessions[:-1])))
    tracks = []
    lbas = []
    previous_byte = previous_lba = 0
    for number, spec in enumerate(specs, 1):
        stride = spec.kind.sector_size + spec.subcode
        gap, gap_remainder = divmod(spec.start - spec.pregap, stride)
        frames, remainder = divmod(spec.end - spec.start, stride)
        if not previous_byte <= spec.pregap <= spec.start < spec.end <= limit or gap_remainder or remainder:
            raise ValueError('NRG track is outside the data area, overlaps another track, or has a partial sector')

        indexes = cues.get(number, {})
        lba = indexes.get(1, spec.lba if spec.lba is not None else previous_lba + gap)
        if dvd:
            lba = 0
        elif not indexes and spec.tao:
            # Legacy TAO sector addresses can omit the gaps between tracks.
            if spec.tao in (b'TINF', b'ETNF') and number not in session_starts:
                lba = max(lba, previous_lba + _LEAD_IN)
            # Newer TAO images can store the pregap immediately before the reported track offset.
            if spec.tao == b'ETN2' and lba - previous_lba >= _LEAD_IN and spec.start - previous_byte >= _LEAD_IN * stride:
                gap = _LEAD_IN
        if lba < previous_lba:
            raise ValueError('NRG track addresses overlap')
        stored = min(gap, lba - previous_lba)
        if stored < gap and number != 1:
            raise ValueError('NRG stored pregap overlaps the preceding track')
        if indexes and (1 not in indexes or indexes.get(0, lba) > lba):
            raise ValueError('Invalid NRG track cue')
        extra = tuple(address - lba for index, address in sorted(indexes.items()) if index > 1)
        if any(not 0 < point < frames or point <= prior for prior, point in zip((0, *extra), extra)):
            raise ValueError('NRG cue index is outside its track or out of order')

        begin = spec.start - stored * stride
        packed = None
        source = file
        offset = spec.start
        if spec.subcode:
            source = InterleavedTrack(file, start=begin, sectors=stored + frames, skip=spec.subcode, number=number, track_type=spec.kind)
            packed = ROMFile(file=file, start=begin, size=(stored + frames) * stride, name=name)
            offset = stored * spec.kind.sector_size
        tracks.append(CUETrack(
            source, start=offset, size=frames * spec.kind.sector_size, number=number, track_type=spec.kind, file_name=name,
            stored_pregap=stored, indexes=extra, subcode_type='RW_RAW' if packed is not None else 'NONE', packed_data=packed,
            subchannel=interleaved_subchannel(
                file, start=begin, sectors=stored + frames, sector_size=spec.kind.sector_size,
            ) if spec.subcode else None,
        ))
        lbas.append(lba)
        previous_byte = spec.end
        previous_lba = lba + frames
    return NRGImage(tracks=tuple(tracks), lbas=tuple(lbas), session_starts=session_starts, dvd=dvd)
