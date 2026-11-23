# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read the tracks and sector addresses stored in Padus DiscJuggler CD images.

   The descriptor follows the sector data. DiscJuggler 3.5 and later typically
   use the track blocks documented by psx-spx and libMirage. The shorter legacy
   blocks and absolute footer offsets follow the CDIrip reader used by Flycast.
'''

from dataclasses import dataclass
from struct import Struct
from typing import TYPE_CHECKING, Self
lazy from itertools import accumulate

from .cue import HIGH_DENSITY_LBA, CUETrack, CUETrackType
lazy from .mds import InterleavedTrack
lazy from ..base import ROMFile
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

_FOOTER: Final = Struct('<II')
_UINT16: Final = Struct('<H')
_UINT32: Final = Struct('<I')
_TRACK_START: Final = Struct('<II')
_VERSIONS: Final = frozenset((0x8000_0004, 0x8000_0005, 0x8000_0006))
_RELATIVE_VERSION: Final = 0x8000_0006
_TRACK_MARK: Final = b'\0\0\x01\0\0\0\xff\xff\xff\xff'
_TRACK_HEADER: Final = b'\xff\xff' + _TRACK_MARK
_MAX_DESCRIPTOR_SIZE: Final = 8 * 1024 * 1024
_LEAD_IN: Final = 150

_TRACK_TYPES: Final = frozendict({
    (0, 2): CUETrackType.AUDIO,
    (1, 0): CUETrackType.MODE1_2048,
    (1, 2): CUETrackType.MODE1_2352,
    (2, 1): CUETrackType.MODE2_2336,
    (2, 2): CUETrackType.MODE2_2352,
})


class _Descriptor:
    '''Bounded cursor over a private copy of the descriptor bytes.'''

    __slots__ = ('data', 'position')

    def __init__(self: Self, data: bytes) -> None:
        self.data = data
        self.position = 0

    def take(self: Self, count: int) -> bytes:
        start = self.position
        end = start + count
        if end > len(self.data):
            raise ValueError('Truncated CDI descriptor')
        self.position = end
        return self.data[start:end]

    def integer(self: Self, layout: Struct = _UINT32) -> int:
        return int(layout.unpack(self.take(layout.size))[0])


@dataclass(frozen=True, slots=True, kw_only=True)
class _Track:
    mode: int
    read_mode: int
    address: int
    frames: int
    pregap: int
    indexes: tuple[int, ...] = ()


def _extended_track(descriptor: _Descriptor) -> _Track:
    header = descriptor.take(0x11)
    if not header.startswith(_TRACK_HEADER):
        raise ValueError('Invalid CDI track signature')
    fields = descriptor.take(header[-1] + 0x1f)
    if fields[-2:] != b'\x98\0':
        raise ValueError('CDI track does not describe a CD')
    count = descriptor.integer(_UINT16)
    if not 2 <= count <= 100:
        raise ValueError('Invalid CDI track index count')
    pregap = descriptor.integer()
    lengths = tuple(descriptor.integer() for _ in range(count - 1))
    text_blocks = descriptor.integer()
    if text_blocks > (len(descriptor.data) - descriptor.position) // 18:
        raise ValueError('Invalid CDI track CD-Text count')
    for _ in range(text_blocks):
        for _ in range(18):
            descriptor.take(descriptor.take(1)[0])
    fields = descriptor.take(0xae)
    address, frames = _TRACK_START.unpack_from(fields, 0x12)
    if pregap + sum(lengths) != frames or not all(lengths):
        raise ValueError('CDI track index lengths do not match its sector count')
    return _Track(
        mode=_UINT32.unpack_from(fields, 0x2)[0],
        read_mode=_UINT32.unpack_from(fields, 0x2a)[0],
        address=address, frames=frames, pregap=pregap, indexes=tuple(accumulate(lengths[:-1])),
    )


def _legacy_track(descriptor: _Descriptor, version: int) -> _Track:
    if descriptor.integer():
        descriptor.take(8)
    if descriptor.take(20) != _TRACK_MARK * 2:
        raise ValueError('Invalid CDI track signature')
    descriptor.take(4)
    descriptor.take(descriptor.take(1)[0])
    descriptor.take(19)
    if descriptor.integer() == 0x8000_0000:
        descriptor.take(8)
    descriptor.take(2)
    pregap, length = _TRACK_START.unpack(descriptor.take(8))
    descriptor.take(6)
    mode = descriptor.integer()
    descriptor.take(12)
    address, frames = _TRACK_START.unpack(descriptor.take(8))
    descriptor.take(16)
    read_mode = descriptor.integer()
    descriptor.take(29)
    if version != 0x8000_0004:
        descriptor.take(5)
        if descriptor.integer() == 0xffff_ffff:
            descriptor.take(78)
    if not length or pregap + length != frames:
        raise ValueError('CDI track lengths do not match its sector count')
    return _Track(mode=mode, read_mode=read_mode, address=address, frames=frames, pregap=pregap)


def _tracks(data: bytes, version: int, *, extended: bool) -> tuple[tuple[_Track, ...], tuple[int, ...]]:
    descriptor = _Descriptor(data)
    sessions = descriptor.take(1)[0] if extended else descriptor.integer(_UINT16)
    if not 1 <= sessions <= 99:
        raise ValueError('Invalid CDI session count')
    tracks: list[_Track] = []
    session_starts = []
    for _ in range(sessions):
        count = descriptor.take(15)[1] if extended else descriptor.integer(_UINT16)
        if len(tracks) + count > 99:
            raise ValueError('Too many CDI tracks')
        if count:
            session_starts.append(len(tracks) + 1)
        for _ in range(count):
            tracks.append(_extended_track(descriptor) if extended else _legacy_track(descriptor, version))
        if not extended:
            descriptor.take(12 if version == 0x8000_0004 else 13)
    if not tracks:
        raise ValueError('CDI descriptor contains no tracks')
    return tuple(tracks), tuple(session_starts)


def _descriptor(file: ROBinary) -> tuple[int, tuple[_Track, ...], tuple[int, ...]]:
    with stream_lock(file):
        position = file.tell()
        try:
            size = file.seek(0, 2)
            if size < _FOOTER.size:
                raise ValueError('Truncated CDI footer')
            file.seek(size - _FOOTER.size)
            footer = file.read(_FOOTER.size)
            if len(footer) != _FOOTER.size:
                raise ValueError('Truncated CDI footer')
            version, offset = _FOOTER.unpack(footer)
            if version not in _VERSIONS:
                raise ValueError('Invalid CDI footer version')
            start = size - offset if version == _RELATIVE_VERSION else offset
            length = size - _FOOTER.size - start
            if start <= 0 or not 0 < length <= _MAX_DESCRIPTOR_SIZE:
                raise ValueError('Invalid CDI descriptor location')
            file.seek(start)
            data = file.read(length)
        finally:
            file.seek(position)

    # Older descriptors use the same footer version as more recent extended images.
    if version == _RELATIVE_VERSION:
        try:
            return start, *_tracks(data, version, extended=True)
        except ValueError as extended_error:
            try:
                return start, *_tracks(data, version, extended=False)
            except ValueError:
                raise extended_error from None
    return start, *_tracks(data, version, extended=False)


def read_cdi(
    file: ROBinary, *, name: str, gd_rom: bool = False,
) -> tuple[tuple[CUETrack, ...], tuple[int, ...], tuple[int, ...]]:
    '''Return CDI track streams, INDEX 01 LBAs, and first track numbers of sessions.

       The streams share the image and use the same synchronization as CUE views.
       Q-only and raw P-W subchannels are excluded from the sector streams. Raw P-W
       sectors are also available in packed form for CHD conversion.
    '''
    limit, specs, session_starts = _descriptor(file)
    tracks = []
    lbas = []
    start = end = 0
    # Some writers omit the initial lead-in and record logical addresses.
    lead_in = _LEAD_IN if specs[0].address + specs[0].pregap >= _LEAD_IN else 0
    for number, spec in enumerate(specs, 1):
        subcode = {3: 16, 4: 96}.get(spec.read_mode, 0)
        read_mode = 2 if subcode else spec.read_mode
        kind = _TRACK_TYPES.get((spec.mode, read_mode))
        if kind is None:
            raise ValueError(f'Unsupported CDI track mode {spec.mode} with read mode {spec.read_mode}')
        sector = kind.sector_size
        stride = sector + subcode
        following = start + spec.frames * stride
        lba = spec.address + spec.pregap - lead_in
        if spec.frames <= spec.pregap or following > limit or lba < end:
            raise ValueError('CDI track lies outside the image or overlaps the preceding track')
        # CUE and GD-ROM CHD address the high-density area from its first program sector.
        high_density_start = gd_rom and number == 3 and lba == HIGH_DENSITY_LBA
        boundary = HIGH_DENSITY_LBA if high_density_start else end
        stored = min(spec.pregap, lba - boundary)
        if stored < spec.pregap and number != 1 and not high_density_start:
            raise ValueError('CDI pregap overlaps the preceding track')
        first = start + (spec.pregap - stored) * stride
        program_frames = spec.frames - spec.pregap
        packed = None
        source = file
        offset = first + stored * sector
        if subcode:
            source = InterleavedTrack(file, start=first, sectors=stored + program_frames, skip=subcode, number=number, track_type=kind)
            offset = stored * sector
            if subcode == 96:
                packed = ROMFile(file=file, start=first, size=(stored + program_frames) * stride, name=name)
        tracks.append(CUETrack(
            source, start=offset, size=program_frames * sector, number=number, track_type=kind, file_name=name,
            stored_pregap=stored, indexes=spec.indexes, subcode_type='RW_RAW' if packed is not None else 'NONE', packed_data=packed,
        ))
        lbas.append(lba)
        start = following
        end = lba + program_frames
    return tuple(tracks), tuple(lbas), session_starts
