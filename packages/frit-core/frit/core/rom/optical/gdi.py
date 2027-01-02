# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Minimal GDI sheet reader exposing the tracks of GD-ROM images as raw bytes.

   GDI sheets have no formal specification. The syntax accepted here is the one
   written by GD-ROM dumping tools and by `chdman extractcd`, as read by
   parse_gdi() in MAME (src/lib/util/cdrom.cpp). The first nonblank line holds
   the number of tracks. Each following nonblank line describes one track with
   six fields separated by whitespace:

   - the track number;
   - the logical block address (LBA) of the track, in sectors;
   - the track type, which is 4 for data tracks and 0 for audio tracks;
   - the sector size, which is 2352 or 2048 for data tracks, and 2352 for audio
     tracks;
   - the name of the file holding the track, which may be enclosed in double
     quotes to allow whitespace in it;
   - the byte offset of the track within that file.

   GDISheet accepts a binary sheet stream and a mapping from file names to
   seekable binary streams, as frit.core.rom.optical.cue.CUESheet does, and exposes the
   tracks as frit.core.rom.optical.cue.CUETrack objects. Data tracks are Mode 1 tracks.
   Track data runs from the offset to that of the next track in the same file,
   or to the end of the file, ignoring a trailing partial sector, and is
   exposed verbatim, so audio is little-endian samples as in bin/cue images. Unlike MAME, which ignores the offset, the offset is
   applied, as other GD-ROM emulators do; it is zero in images written by
   common tools. Sheets containing a null byte are rejected before they are
   decoded, unless the encoding is one, such as UTF-16, that uses null bytes
   to encode ASCII text.
'''

import re

from typing import TYPE_CHECKING, Final

lazy from .cue import CUETrack, CUETrackType, _reject_null_bytes

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Self

    from ...types.file import ROBinary

_COUNT: Final = re.compile(r'[0-9]{1,2}')
_ENTRY: Final = re.compile(r'([0-9]+)\s+([0-9]+)\s+([0-9]+)\s+([0-9]+)\s+(?:"([^"]+)"|([^\s"]+))\s+([0-9]+)')
_DATA: Final = 4
_AUDIO: Final = 0


def _track_type(kind: int, sector_size: int) -> CUETrackType:
    if kind == _DATA and sector_size == 2352:
        return CUETrackType.MODE1_2352
    if kind == _DATA and sector_size == 2048:
        return CUETrackType.MODE1_2048
    if kind == _AUDIO and sector_size == 2352:
        return CUETrackType.AUDIO
    raise ValueError(f'Unsupported GDI track type {kind} with sector size {sector_size}')


def _parse(text: str) -> tuple[tuple[int, int, CUETrackType, str, int], ...]:
    '''Parse a GDI sheet into the number, LBA, type, file name, and offset of each track, sorted by track number.'''
    lines = [(number, line.strip()) for number, line in enumerate(text.splitlines(), 1) if line.strip()]
    if not lines or _COUNT.fullmatch(lines[0][1]) is None or not int(lines[0][1]):
        raise ValueError('GDI sheet requires a track count')
    count = int(lines[0][1])
    entries = {}
    for line_number, line in lines[1:]:
        match = _ENTRY.fullmatch(line)
        if match is None:
            raise ValueError(f'GDI line {line_number}: Invalid track entry')
        number = int(match[1])
        if not 1 <= number <= count or number in entries:
            raise ValueError(f'GDI line {line_number}: Track number is out of range or not unique')
        try:
            track_type = _track_type(int(match[3]), int(match[4]))
        except ValueError as exc:
            raise ValueError(f'GDI line {line_number}: {exc}') from exc
        entries[number] = (number, int(match[2]), track_type, match[5] or match[6], int(match[7]))
    if len(entries) != count:
        raise ValueError('GDI sheet is missing tracks')
    return tuple(entries[number] for number in sorted(entries))


def gdi_file_names(file: ROBinary, /, *, encoding: str = 'utf-8-sig') -> tuple[str, ...]:
    '''Return the names of the files that a GDI sheet refers to, without needing the files.

       Sheets are read as GDISheet reads them, and raise the same exceptions if they cannot be parsed.'''
    file.seek(0)
    data = file.read()
    _reject_null_bytes(data, encoding, 'GDI sheet')
    return tuple(dict.fromkeys(entry[3] for entry in _parse(data.decode(encoding))))


class GDISheet:
    '''Expose the tracks of a GDI sheet, sorted by track number, and their LBAs.

       Example: GDISheet(gdi_stream, files={'track01.bin': data_stream}, name='disc.gdi').
       File names are case-sensitive mapping keys. `lbas` holds the LBA of each
       track, in the same order as `tracks`. Invalid sheets, tracks lying
       outside their files, and tracks overlapping on the disc raise ValueError,
       and missing files raise KeyError.
    '''
    __slots__ = ('_tracks', '_lbas', '_name')

    def __init__(self: Self, file: ROBinary, *, files: Mapping[str, ROBinary], name: str = 'GDI sheet', encoding: str = 'utf-8-sig') -> None:
        file.seek(0)
        data = file.read()
        _reject_null_bytes(data, encoding, 'GDI sheet')
        entries = _parse(data.decode(encoding))
        file.seek(0)
        tracks = []
        end = 0
        for number, lba, track_type, file_name, offset in entries:
            source = files[file_name]
            following = min((entry[4] for entry in entries if entry[3] == file_name and entry[4] > offset), default=None)
            size = source.seek(0, 2)
            sectors = ((size if following is None else min(size, following)) - offset) // track_type.sector_size
            if sectors <= 0:
                raise ValueError('GDI track lies outside its file')
            if lba < end:
                raise ValueError('GDI tracks overlap')
            end = lba + sectors
            tracks.append(CUETrack(
                source, start=offset, size=sectors * track_type.sector_size, number=number, track_type=track_type, file_name=file_name,
            ))
        self._tracks = tuple(tracks)
        self._lbas = tuple(entry[1] for entry in entries)
        self._name = name

    @property
    def tracks(self: Self) -> tuple[CUETrack, ...]:
        return self._tracks

    @property
    def lbas(self: Self) -> tuple[int, ...]:
        return self._lbas

    @property
    def name(self: Self) -> str:
        return self._name
