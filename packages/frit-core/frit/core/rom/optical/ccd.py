# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Minimal reader for CloneCD (CCD/IMG) disc images.

   The CCD format has no published specification. The syntax read here is the
   one written by CloneCD and read by libMirage (images/image-ccd/parser.c).
   A CCD file is an INI-style text file whose sections are read as follows;
   others, such as `[CloneCD]` and `[CDText]`, are ignored:

   - `[Entry N]` sections each hold one entry of the full TOC of the disc,
     with `Session`, `Point`, `Control` and `PLBA` keys. Entries with a
     `Point` of 1 through 99 give the LBA of the INDEX 01 of each track as
     `PLBA`, and an entry with a `Point` of 0xA2 gives the LBA of the
     lead-out of its session. The `PSec` of an entry with a `Point` of 0xA0
     is the disc type of its session, which is 0x10 for CD-i.
   - `[TRACK N]` sections hold the `MODE` of track N (0 for audio, 1 for
     Mode 1, and 2 for Mode 2), and the LBAs of its `INDEX 0`, `INDEX 1`,
     and any later indexes, which are read until the first one missing.
   - The `Control` of an entry with a `Point` of 1 through 99 is the control
     field of its track, as described for frit.core.rom.optical.subchannel.

   The IMG file holds the raw 2352-byte sectors of every track one after
   another, starting at the INDEX 00 of each track, or at its INDEX 01 if it
   has no INDEX 00, and running to the INDEX 00 of the next track of its
   session, or to the lead-out of the session for the last track. Sectors
   that are not part of any track, such as the lead-out and lead-in areas
   between sessions, are not stored. Subchannel data is stored in a separate
   SUB file holding 96 bytes for each sector of the IMG file in the channel
   form described for frit.core.rom.optical.subchannel. It is not read here;
   frit.core.rom.optical.base.load_ccd() attaches it to the tracks.

   Each track is exposed from its INDEX 01, as for a track of a CUE sheet
   read by frit.core.rom.optical.cue. Tracks without a `MODE` are treated as data
   tracks if their `Control` field marks them as data, using the mode byte of
   the header of their first sector, and as audio tracks otherwise.
'''

import re

from typing import TYPE_CHECKING, Final

from .cue import CUETrack, CUETrackType, _reject_null_bytes

if TYPE_CHECKING:
    from typing import Self

    from ...types.file import ROBinary

SECTOR_SIZE: Final = 2352

_SECTION: Final = re.compile(r'\[\s*([^\]]+?)\s*\]')
_ENTRY_SECTION: Final = re.compile(r'ENTRY\s+([0-9]+)')
_TRACK_SECTION: Final = re.compile(r'TRACK\s+([0-9]+)')
_LEAD_IN: Final = 0xA0
_LEAD_OUT: Final = 0xA2
_DATA_CONTROL: Final = 0x04
_CONTROL_MASK: Final = 0x0F
_CD_I: Final = 0x10
_MODE_BYTE: Final = 0x0F
# The same limit as frit.core.rom.optical.base.MAX_CUE_SIZE.
_MAX_SIZE: Final = 0x1_0000

_MODES: Final = frozendict({
    0: CUETrackType.AUDIO,
    1: CUETrackType.MODE1_2352,
    2: CUETrackType.MODE2_2352,
})


def _integer(value: str) -> int:
    '''Parse a decimal or `0x`-prefixed hexadecimal integer, as written by CloneCD.'''
    try:
        return int(value, 16) if value.lower().startswith('0x') else int(value)
    except ValueError as exc:
        raise ValueError(f'Invalid CCD number: {value}') from exc


def _parse(text: str) -> dict[str, dict[str, str]]:
    sections: dict[str, dict[str, str]] = {}
    current = None
    for line_number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith((';', '#')):
            continue
        match = _SECTION.fullmatch(line)
        if match is not None:
            name = ' '.join(match[1].upper().split())
            if name in sections:
                raise ValueError(f'CCD line {line_number}: Duplicate section [{match[1]}]')
            current = sections[name] = {}
        elif '=' in line and current is not None:
            key, value = line.split('=', 1)
            current[' '.join(key.upper().split())] = value.strip()
        else:
            raise ValueError(f'CCD line {line_number}: Invalid line')
    if 'CLONECD' not in sections:
        raise ValueError('File is not a CCD file')
    return sections


def _key(section: dict[str, str], key: str, what: str) -> int:
    if key not in section:
        raise ValueError(f'{what} has no {key} key')
    return _integer(section[key])


class CCDImage:
    '''Expose the tracks of a CloneCD image, sorted by track number, and their LBAs.

       Example: CCDImage(ccd_stream, image=img_stream, image_name='disc.img').
       The CCD file is read using `encoding`. Files containing a null byte are rejected before they are decoded,
       unless the encoding is one, such as UTF-16, that uses null bytes to encode ASCII text. Invalid files, and
       tracks that lie outside the IMG file, raise ValueError.'''
    __slots__ = ('_tracks', '_lbas')

    def __init__(self: Self, file: ROBinary, *, image: ROBinary, image_name: str = 'disc.img', encoding: str = 'utf-8-sig') -> None:
        if file.seek(0, 2) > _MAX_SIZE:
            raise ValueError('File is too large to be a CCD file')
        file.seek(0)
        raw = file.read()
        _reject_null_bytes(raw, encoding, 'CCD file')
        sections = _parse(raw.decode(encoding))
        file.seek(0)
        starts: dict[int, tuple[int, int, int]] = {}
        lead_outs: dict[int, int] = {}
        cd_i: set[int] = set()
        for name, section in sections.items():
            match = _ENTRY_SECTION.fullmatch(name)
            if match is None:
                continue
            what = f'CCD entry {match[1]}'
            point, session = _key(section, 'POINT', what), _key(section, 'SESSION', what)
            if point == _LEAD_IN and _integer(section.get('PSEC', '0')) == _CD_I:
                cd_i.add(session)
            elif point == _LEAD_OUT:
                lead_outs[session] = _key(section, 'PLBA', what)
            elif 1 <= point <= 99:
                if point in starts:
                    raise ValueError('CCD track numbers are not unique')
                starts[point] = (session, _key(section, 'PLBA', what), _integer(section.get('CONTROL', '0')) & _CONTROL_MASK)
        if not starts:
            raise ValueError('CCD file has no tracks')
        numbers = sorted(starts)
        total = image.seek(0, 2)
        offset = 0
        tracks = []
        for index, number in enumerate(numbers):
            session, lba, control = starts[number]
            details = sections.get(f'TRACK {number}', {})
            index0 = _integer(details['INDEX 0']) if 'INDEX 0' in details else lba
            following = numbers[index + 1] if index + 1 < len(numbers) else None
            if following is not None and starts[following][0] == session:
                next_details = sections.get(f'TRACK {following}', {})
                end = _integer(next_details['INDEX 0']) if 'INDEX 0' in next_details else starts[following][1]
            elif session in lead_outs:
                end = lead_outs[session]
            else:
                raise ValueError(f'CCD session {session} has no lead-out entry')
            if not index0 <= lba < end:
                raise ValueError(f'CCD track {number} has invalid indexes')
            start = offset + (lba - index0) * SECTOR_SIZE
            offset += (end - index0) * SECTOR_SIZE
            if offset > total:
                raise ValueError('CCD track lies outside the IMG file')
            if 'MODE' in details:
                mode = _integer(details['MODE'])
                if mode not in _MODES:
                    raise NotImplementedError(f'CCD track mode {mode} is not supported')
                track_type = _MODES[mode]
            elif control & _DATA_CONTROL:
                image.seek(start + _MODE_BYTE)
                track_type = CUETrackType.MODE2_2352 if image.read(1) == b'\x02' else CUETrackType.MODE1_2352
            else:
                track_type = CUETrackType.AUDIO
            if session in cd_i and track_type is CUETrackType.MODE2_2352:
                track_type = CUETrackType.CDI_2352
            indexes: list[int] = []
            while f'INDEX {len(indexes) + 2}' in details:
                indexes.append(_integer(details[f'INDEX {len(indexes) + 2}']) - lba)
            if any(not (indexes[i - 1] if i else 0) < value < end - lba for i, value in enumerate(indexes)):
                raise ValueError(f'CCD track {number} has invalid indexes')
            tracks.append(CUETrack(
                image, start=start, size=offset - start, number=number, track_type=track_type, file_name=image_name,
                stored_pregap=lba - index0, indexes=tuple(indexes), control=control,
            ))
        self._tracks = tuple(tracks)
        self._lbas = tuple(starts[number][1] for number in numbers)

    @property
    def tracks(self: Self) -> tuple[CUETrack, ...]:
        return self._tracks

    @property
    def lbas(self: Self) -> tuple[int, ...]:
        return self._lbas
