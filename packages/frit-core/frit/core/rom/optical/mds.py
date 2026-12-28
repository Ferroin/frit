# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Minimal reader for Alcohol 120% Media Descriptor (MDS/MDF) disc images.

   The MDS format has no published specification. The layout read here is
   the one documented by libMirage (images/image-mds/image-mds.h) for MDS
   version 1 files, which are written by Alcohol 52% and 120% and by other
   tools compatible with them. All integers are little-endian.

   The file starts with an 88-byte header holding the signature `MEDIA
   DESCRIPTOR` (0x0), the major and minor version (0x10), the medium type
   (0x12, 16 bits; 0x00, 0x01 and 0x02 for CD-ROM, CD-R and CD-RW, and 0x10
   and 0x12 for DVD-ROM and DVD-R), the number of sessions (0x14, 16 bits),
   and the offset of the session blocks (0x50, 32 bits).

   Each 24-byte session block holds the session start and end addresses
   (0x0 and 0x4, signed 32 bits), the session number (0x8, 16 bits), the
   number of track blocks (0xA, 8 bits), the first and last track numbers
   (0xC and 0xE, 16 bits), and the offset of its track blocks (0x14, 32
   bits).

   Each 80-byte track block holds the track mode (0x0), the subchannel mode
   (0x1), the TOC fields of the track (ADR/Control at 0x2, POINT at 0x4,
   PMIN, PSEC and PFRAME at 0x9), the offset of the extra block (0xC, 32
   bits), the size of each sector as stored (0x10, 16 bits), the LBA of the
   track (0x24, 32 bits), the offset of the track data in the data file
   (0x28, 64 bits), the number of data files (0x30, 32 bits), and the offset
   of the footer naming the data file (0x34, 32 bits). Blocks with a POINT
   of 0xA0 and above describe the lead-in rather than a track; the PSEC of
   the 0xA0 block is the disc type of the session, 0x10 for CD-i.

   The 8-byte extra block of a CD track holds the length of its pregap and
   the length of the track itself, in sectors. Pregaps are not stored in the
   data file. The 16-byte footer holds the offset of the file name (0x0) and
   whether it is UTF-16 (0x4). A file name of the form `*.ext` names the file
   with the name of the MDS file and the extension `ext`.

   The low 3 bits of the track mode give the sector type: 1 for audio, 2 for
   Mode 1, 4 for Mode 2 Form 1, 5 for Mode 2 Form 2, and 0, 3 or 7 for Mode 2.
   A subchannel mode of 8 means that 96 bytes of interleaved P-W subchannel
   data follow each sector, which are left out of the exposed track data, and
   a subchannel mode of 0 means there is none. Subchannel data is attached to
   its track as its `subchannel`, as described for frit.core.rom.optical.cue.CUETrack.
   The ADR/control byte of a track block holds the ADR in its high four bits
   and the control field of the track, as described for
   frit.core.rom.optical.subchannel, in its low four bits, as libMirage reads
   it; the control field is attached to CD tracks as their `control`.

   Track data begins at the start offset of the track and holds the number
   of sectors given by its extra block, which excludes its pregap, so tracks
   match the tracks of a CUE sheet as read by frit.core.rom.optical.cue. DVD tracks
   have no extra block, and run to the end of the data file. Images split
   into several data files are not supported.
'''

import re
import struct

from typing import TYPE_CHECKING, Final, cast

from .cue import CUETrack, CUETrackType, _iter_sector_data
lazy from .subchannel import interleaved_subchannel

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import Self

    from ...types.file import ROBinary

MDS_SIGNATURE: Final = b'MEDIA DESCRIPTOR'

# Medium types of the MDS header.
CD_MEDIA: Final = frozenset((0x00, 0x01, 0x02))
DVD_MEDIA: Final = frozenset((0x10, 0x12))

_HEADER: Final = struct.Struct('<16s2BHH')
_HEADER_SIZE: Final = 0x58
_SESSIONS_OFFSET: Final = 0x50
_SESSION: Final = struct.Struct('<iiHBxHHxxxxI')
_TRACK: Final = struct.Struct('<BBBxBxxxxBBBIH18xIQII24x')
_EXTRA: Final = struct.Struct('<II')
_FOOTER: Final = struct.Struct('<II8x')
_SUBCHANNEL_SIZE: Final = 96
_SUBCHANNEL_INTERLEAVED: Final = 0x08
_CONTROL_MASK: Final = 0x0F
_CD_I: Final = 0x10
_DVD_SECTOR_SIZE: Final = 0x800
_WILDCARD: Final = re.compile(r'\*\.(\w+)')
_MAX_SIZE: Final = 0x10_0000

# Track types by the low 3 bits of the track mode, and the size of the sector without any subchannel data.
_TRACK_TYPES: Final = frozendict({
    (0x1, 2352): CUETrackType.AUDIO,
    (0x2, 2048): CUETrackType.MODE1_2048,
    (0x2, 2352): CUETrackType.MODE1_2352,
    (0x4, 2048): CUETrackType.MODE2_2048,
    (0x0, 2336): CUETrackType.MODE2_2336,
    (0x3, 2336): CUETrackType.MODE2_2336,
    (0x4, 2336): CUETrackType.MODE2_2336,
    (0x5, 2336): CUETrackType.MODE2_2336,
    (0x7, 2336): CUETrackType.MODE2_2336,
    (0x0, 2352): CUETrackType.MODE2_2352,
    (0x3, 2352): CUETrackType.MODE2_2352,
    (0x4, 2352): CUETrackType.MODE2_2352,
    (0x5, 2352): CUETrackType.MODE2_2352,
    (0x7, 2352): CUETrackType.MODE2_2352,
})

# Track types used instead for the Mode 2 tracks of CD-i sessions.
_CD_I_TYPES: Final = frozendict({
    CUETrackType.MODE2_2336: CUETrackType.CDI_2336,
    CUETrackType.MODE2_2352: CUETrackType.CDI_2352,
})


class InterleavedTrack(CUETrack):
    '''Track data stored with `skip` bytes of other data, such as subchannel data, after each sector.

       Only the sector data is exposed, so the size of the track is that of its sectors alone. `subchannel` and `control` are
       set as for frit.core.rom.optical.cue.CUETrack.'''
    __slots__ = ('_skip',)

    def __init__(
        self: Self, file: ROBinary, *, start: int, sectors: int, skip: int, number: int, track_type: CUETrackType, file_name: str = '',
        subchannel: ROBinary | None = None, control: int | None = None,
    ) -> None:
        super().__init__(
            file, start=start, size=sectors * track_type.sector_size, number=number, track_type=track_type, file_name=file_name,
            subchannel=subchannel, control=control,
        )
        self._skip = skip

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.size - self._position)
        if size >= 0:
            remaining = min(size, remaining)
        sector_size = self.sector_size
        chunks = []
        for chunk, length in _iter_sector_data(
            self._file, self._lock, start=self._start, stride=sector_size + self._skip, offset=0, size=sector_size,
            position=self._position, count=remaining,
        ):
            if len(chunk) != length:
                raise ValueError('Truncated MDF data')
            self._position += length
            chunks.append(chunk)
        return b''.join(chunks)

    def read_skipped(self: Self, sectors: int) -> bytes:
        '''The data stored after each of the first `sectors` sectors, joined in order.'''
        chunks = []
        with self._lock:
            for sector in range(min(sectors, self.size // self.sector_size)):
                self._file.seek(self._start + sector * (self.sector_size + self._skip) + self.sector_size)
                chunks.append(self._file.read(self._skip))
        return b''.join(chunks)

    @property
    def skip(self: Self) -> int:
        '''The number of bytes stored after each sector.'''
        return self._skip


def _unpack(layout: struct.Struct, data: bytes, offset: int, what: str) -> tuple[int, ...]:
    if offset < _HEADER_SIZE or offset + layout.size > len(data):
        raise ValueError(f'MDS {what} lies outside the file')
    return cast('tuple[int, ...]', layout.unpack_from(data, offset))


def _file_name(data: bytes, offset: int, wide: bool, mds_name: str) -> tuple[str, str | None]:
    '''Read the name of a data file, returning it with its extension if it is named after the MDS file.'''
    if offset < _HEADER_SIZE or offset >= len(data):
        raise ValueError('MDS file name lies outside the file')
    if wide:
        end = offset
        while end + 1 < len(data) and data[end:end + 2] != b'\0\0':
            end += 2
        name = data[offset:end].decode('utf-16-le')
    else:
        end = data.find(b'\0', offset)
        name = data[offset:end if end >= 0 else len(data)].decode('latin-1')
    match = _WILDCARD.fullmatch(name)
    if match is not None:
        stem = mds_name.rsplit('.', 1)[0] if '.' in mds_name else mds_name
        return f'{stem}.{match[1]}', f'.{match[1]}'
    if not name:
        raise ValueError('MDS data file name is empty')
    return name, None


def _read(file: ROBinary) -> tuple[bytes, int, int]:
    '''Read an MDS file, returning its data, its medium type, and its number of sessions.'''
    size = file.seek(0, 2)
    if size > _MAX_SIZE:
        raise ValueError('File is too large to be an MDS file')
    file.seek(0)
    data = file.read()
    file.seek(0)
    if len(data) < _HEADER_SIZE:
        raise ValueError('File is too small to be an MDS file')
    signature, major, _minor, medium, session_count = _HEADER.unpack_from(data)
    if signature != MDS_SIGNATURE:
        raise ValueError('File is not an MDS file')
    if major != 1:
        raise NotImplementedError(f'MDS version {major} files are not supported')
    if medium not in CD_MEDIA | DVD_MEDIA:
        raise NotImplementedError(f'MDS medium type 0x{medium:02X} is not supported')
    if not session_count:
        raise ValueError('MDS file has no sessions')
    return data, medium, session_count


def _sessions(data: bytes, session_count: int) -> Iterator[list[tuple[int, ...]]]:
    '''Yield the track blocks of each session of an MDS file.'''
    (sessions_offset,) = struct.unpack_from('<I', data, _SESSIONS_OFFSET)
    for index in range(session_count):
        _start, _end, _number, block_count, _first, _last, blocks_offset = _unpack(
            _SESSION, data, sessions_offset + index * _SESSION.size, 'session block')
        yield [_unpack(_TRACK, data, blocks_offset + block * _TRACK.size, 'track block') for block in range(block_count)]


def mds_file_names(file: ROBinary, /, *, name: str = 'disc.mds') -> tuple[str, ...]:
    '''Return the names of the data files that an MDS file refers to, without needing the files.

       `name` is the name of the MDS file, which `*.ext` names are expanded with. This includes the names of tracks that are
       split into several files, which MDSDescriptor does not support. Files whose structure is invalid raise ValueError, and
       unsupported versions and medium types raise NotImplementedError.'''
    data, _medium, session_count = _read(file)
    footers: dict[int, str] = {}
    numbers = set()
    for blocks in _sessions(data, session_count):
        for _mode, _subchannel, _control, point, *_other, file_count, footer in blocks:
            if not 1 <= point <= 99:
                continue
            if point in numbers:
                raise ValueError('MDS track numbers are not unique')
            numbers.add(point)
            for position in range(footer, footer + file_count * _FOOTER.size, _FOOTER.size):
                if position not in footers:
                    offset, wide = _unpack(_FOOTER, data, position, 'footer')
                    footers[position] = _file_name(data, offset, bool(wide), name)[0]
    if not footers:
        raise ValueError('MDS file names no data files')
    return tuple(dict.fromkeys(footers.values()))


class MDSDescriptor:
    '''Expose the tracks of an MDS file, sorted by track number, and their LBAs.

       Example: MDSDescriptor(mds_stream, files={'disc.mdf': data_stream}, name='disc.mds').
       `files` maps data file names, after `*.ext` names are expanded using `name`, to their data, as for
       frit.core.rom.optical.cue.CUESheet. `dvd` indicates whether the medium is a DVD, and `files_used` holds the
       names of the data files used, in the order they are first used. `wildcard_files` maps those of them that are
       only named as `*.ext` to their extensions. Files that are not MDS version 1
       files or whose structure is invalid raise ValueError, unsupported features raise NotImplementedError,
       and missing data files raise KeyError.'''
    __slots__ = ('_tracks', '_lbas', '_dvd', '_files_used', '_wildcard_files')

    def __init__(self: Self, file: ROBinary, *, files: Mapping[str, ROBinary], name: str = 'disc.mds') -> None:
        data, medium, session_count = _read(file)
        self._dvd = medium in DVD_MEDIA
        tracks: dict[int, tuple[CUETrack, int]] = {}
        used: dict[str, str | None] = {}
        end = None
        for blocks in _sessions(data, session_count):
            cd_i = any(block[3] == 0xA0 and block[5] == _CD_I for block in blocks)
            for mode, subchannel, adr_ctl, point, _pmin, _psec, _pframe, extra_offset, stored_size, lba, start, file_count, footer in blocks:
                if not 1 <= point <= 99:
                    continue
                if point in tracks:
                    raise ValueError('MDS track numbers are not unique')
                if file_count != 1:
                    raise NotImplementedError('MDS tracks split into several data files are not supported')
                if subchannel not in (0, _SUBCHANNEL_INTERLEAVED):
                    raise NotImplementedError(f'MDS subchannel mode 0x{subchannel:02X} is not supported')
                skip = _SUBCHANNEL_SIZE if subchannel else 0
                sector_size = stored_size - skip
                if self._dvd:
                    track_type = CUETrackType.MODE1_2048
                    if sector_size != _DVD_SECTOR_SIZE:
                        raise ValueError('MDS DVD sectors must be 2048 bytes')
                else:
                    if (mode & 0x07, sector_size) not in _TRACK_TYPES:
                        raise NotImplementedError(f'MDS track mode 0x{mode:02X} with {sector_size}-byte sectors is not supported')
                    track_type = _TRACK_TYPES[mode & 0x07, sector_size]
                    if cd_i:
                        track_type = _CD_I_TYPES.get(track_type, track_type)
                offset, wide = _unpack(_FOOTER, data, footer, 'footer')
                file_name, extension = _file_name(data, offset, bool(wide), name)
                source = files[file_name]
                used[file_name] = extension if used.get(file_name, extension) is not None else None
                total = source.seek(0, 2)
                if self._dvd:
                    sectors = (total - start) // stored_size
                else:
                    _pregap, sectors = _unpack(_EXTRA, data, extra_offset, 'extra block')
                if sectors <= 0 or start + sectors * stored_size > total:
                    raise ValueError('MDS track lies outside its data file')
                if end is not None and lba < end:
                    raise ValueError('MDS tracks overlap')
                end = lba + sectors
                track = InterleavedTrack(
                    source, start=start, sectors=sectors, skip=skip, number=point, track_type=track_type, file_name=file_name,
                    subchannel=interleaved_subchannel(source, start=start, sectors=sectors, sector_size=sector_size),
                    control=None if self._dvd else adr_ctl & _CONTROL_MASK,
                ) if skip else CUETrack(
                    source, start=start, size=sectors * sector_size, number=point, track_type=track_type, file_name=file_name,
                    control=None if self._dvd else adr_ctl & _CONTROL_MASK,
                )
                tracks[point] = (track, lba)
        if not tracks:
            raise ValueError('MDS file has no tracks')
        ordered = [tracks[number] for number in sorted(tracks)]
        self._tracks = tuple(track for track, _ in ordered)
        self._lbas = tuple(lba for _, lba in ordered)
        self._files_used = tuple(used)
        self._wildcard_files = frozendict((file_name, extension) for file_name, extension in used.items() if extension is not None)

    @property
    def tracks(self: Self) -> tuple[CUETrack, ...]:
        return self._tracks

    @property
    def lbas(self: Self) -> tuple[int, ...]:
        return self._lbas

    @property
    def dvd(self: Self) -> bool:
        return self._dvd

    @property
    def files_used(self: Self) -> tuple[str, ...]:
        return self._files_used

    @property
    def wildcard_files(self: Self) -> frozendict[str, str]:
        return self._wildcard_files
