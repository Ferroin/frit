# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Writers for synthetic CloneCD (CCD/IMG), Alcohol 120% (MDS/MDF), and Nero (NRG) disc images, shared between test modules.

   None of these formats has a published specification. The layouts written here follow the descriptions of the
   formats in libMirage: images/image-ccd/parser.c for CloneCD images, images/image-mds/image-mds.h and parser.c for
   MDS version 1 images, and images/image-nrg/image-nrg.h and parser.c for version 2 NRG images.

   CloneCD images hold the raw 2352-byte sectors of every track one after another, each starting at its INDEX 00,
   in an IMG file named after the CCD file. The CCD file is an INI file holding the full TOC of the disc as
   `[Entry N]` sections and the mode and index addresses of each track as `[TRACK N]` sections. SUB files hold
   96 bytes of subchannel data for each sector, as 12 bytes for each of the P through W channels.

   MDS files hold an 88-byte header, 24-byte session blocks, 80-byte track blocks for the TOC entries of each
   session, 8-byte extra blocks holding the pregap and length of each track, and 16-byte footers pointing at the
   name of the data file. Pregaps are not stored in the MDF file.

   NRG files hold the sectors of every track, each preceded by its pregap, followed by big-endian chunks of an 8-byte
   tag and length header: a CUEX chunk holding the signed LBA of each index of each track, a DAOX chunk holding the
   sector size, mode, and pregap, start, and end offsets of each track, an SINF chunk holding the number of tracks of
   each session, an MTYP chunk holding the medium type, and an empty END! chunk. A NER5 footer holds the offset of the
   first chunk.'''

import struct
import zlib

from dataclasses import dataclass
from typing import TYPE_CHECKING

lazy from frit.core.file import open_file
lazy from frit.core.rom.optical.base import load_cue
lazy from frit.core.rom.optical.cue import CUETrackType
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path
    from typing import Final

    from frit.core.rom.base import ROMPart
    from frit.core.rom.optical.base import OpticalROM

RAW_SECTOR: Final = 2352
SUBCODE_SIZE: Final = 96

# MDS track modes from libMirage's image-mds.h.
_MDS_MODES: Final = frozendict({'AUDIO': 0xA9, 'MODE1': 0xAA, 'MODE2': 0xAB})
_CCD_MODES: Final = frozendict({'AUDIO': 0, 'MODE1': 1, 'MODE2': 2})
# NRG track modes from libMirage's image-nrg.h, by mode and sector size.
_NRG_MODES: Final = frozendict({('MODE1', 2048): 0x00, ('MODE1', RAW_SECTOR): 0x05, ('MODE2', RAW_SECTOR): 0x06, ('AUDIO', RAW_SECTOR): 0x07})
_NRG_CD: Final = 0x01


@dataclass(frozen=True, slots=True, kw_only=True)
class DescriptorTrack:
    '''A track of a synthetic image.

       `mode` is `AUDIO`, `MODE1`, or `MODE2`. `data` holds the sectors of the track from its INDEX 01, `lba` the LBA
       of its INDEX 01, and `pregap` the number of sectors of its pregap. `sector_size` is the size of each sector
       of `data`. `subcode` optionally holds 96 bytes of interleaved subchannel data for each sector, stored with the
       sectors of an MDF file. `control` optionally overrides the control field of the track in MDS files.'''
    number: int
    mode: str
    data: bytes
    lba: int
    pregap: int = 0
    sector_size: int = RAW_SECTOR
    subcode: bytes | None = None
    session: int = 1
    control: int | None = None


def _msf(lba: int) -> tuple[int, int, int]:
    minutes, rest = divmod(lba + 150, 75 * 60)
    seconds, frames = divmod(rest, 75)
    return minutes, seconds, frames


def write_ccd(
    directory: Path, tracks: Sequence[DescriptorTrack], *, name: str = 'disc', cd_i: bool = False, sub: bytes | None = None,
    lead_outs: dict[int, int] | None = None,
) -> Path:
    '''Write a CloneCD image of `tracks`, which must have sectors of RAW_SECTOR bytes, and return the path of the CCD file.

       Pregaps are written as zero bytes before each track. `sub` is written as the SUB file if given. The lead-out
       of each session follows its last track unless given in `lead_outs`.'''
    sessions = sorted({track.session for track in tracks})
    lines = ['[CloneCD]', 'Version=3', '[Disc]', f'Sessions={len(sessions)}', 'DataTracksScrambled=0', 'CDTextLength=0']
    entries = []

    for session in sessions:
        in_session = [track for track in tracks if track.session == session]
        last = in_session[-1]
        end = (lead_outs or {}).get(session, last.lba + len(last.data) // RAW_SECTOR)
        entries.append((session, 0xA0, 0x04, 0, 0x20 if not cd_i else 0x10, 0, 0))
        entries.append((session, 0xA1, 0x04, 0, 0, 0, 0))
        entries.append((session, 0xA2, 0x04, end, 0, 0, 0))
        entries += [(session, track.number, 0x00 if track.mode == 'AUDIO' else 0x04, track.lba, 0, 0, 0) for track in in_session]

    for index, (session, point, control, plba, psec, _, _) in enumerate(entries):
        minutes, seconds, frames = _msf(plba)
        lines += [
            f'[Entry {index}]', f'Session={session}', f'Point=0x{point:02x}', 'ADR=0x01', f'Control=0x{control:02x}', 'TrackNo=0',
            'AMin=0', 'ASec=0', 'AFrame=0', 'ALBA=-150', 'Zero=0', f'PMin={minutes}', f'PSec={psec if point == 0xA0 else seconds}',
            f'PFrame={frames}', f'PLBA={plba}',
        ]

    for track in tracks:
        lines += [f'[TRACK {track.number}]', f'MODE={_CCD_MODES[track.mode]}']
        if track.pregap:
            lines.append(f'INDEX 0={track.lba - track.pregap}')
        lines.append(f'INDEX 1={track.lba}')

    ccd = directory / f'{name}.ccd'
    ccd.write_text('\r\n'.join(lines) + '\r\n', encoding='ascii')
    (directory / f'{name}.img').write_bytes(b''.join(bytes(track.pregap * RAW_SECTOR) + track.data for track in tracks))
    if sub is not None:
        (directory / f'{name}.sub').write_bytes(sub)
    return ccd


def write_mds(
    directory: Path, tracks: Sequence[DescriptorTrack], *, name: str = 'disc', dvd: bool = False, cd_i: bool = False,
    data_file: str = '*.mdf', wide: bool = False, version: int = 1, medium: int | None = None,
) -> Path:
    '''Write an MDS version 1 image of `tracks` in a single session, and return the path of the MDS file.

       `data_file` is the name of the data file as stored in the MDS file, where
       `*.mdf` names the file after the MDS file.'''
    header_size, session_size, block_size = 0x58, 24, 80
    lead_in = 3
    count = lead_in + len(tracks)
    blocks_offset = header_size + session_size
    extras_offset = blocks_offset + count * block_size
    footer_offset = extras_offset + len(tracks) * 8
    name_offset = footer_offset + 16
    header = bytearray(header_size)
    header[:16] = b'MEDIA DESCRIPTOR'
    header[0x10:0x12] = bytes((version, 5))
    struct.pack_into('<HH', header, 0x12, (0x10 if dvd else 0x00) if medium is None else medium, 1)
    struct.pack_into('<I', header, 0x50, header_size)
    last = tracks[-1]
    end = last.lba + len(last.data) // last.sector_size
    session = struct.pack('<iiHBBHHII', -150, end, 1, count, lead_in, tracks[0].number, last.number, 0, blocks_offset)
    blocks = []
    for point, value in ((0xA0, tracks[0].number), (0xA1, last.number), (0xA2, 0)):
        psec = (0x10 if cd_i else 0x20) if point == 0xA0 else 0
        blocks.append(struct.pack('<BBBBBBBBBBBBIH18xIQII24x', 0, 0, 0x14, 0, point, 0, 0, 0, 0, value, psec, 0, 0, 0, 0, 0, 0, 0))
    data = bytearray()
    extras = b''
    for index, track in enumerate(tracks):
        sector_size = track.sector_size
        sectors = len(track.data) // sector_size
        stored = sector_size + (SUBCODE_SIZE if track.subcode is not None else 0)
        minutes, seconds, frames = _msf(track.lba)
        control = track.control if track.control is not None else 0 if track.mode == 'AUDIO' else 4
        blocks.append(struct.pack(
            '<BBBBBBBBBBBBIH18xIQII24x', 0x02 if dvd else _MDS_MODES[track.mode], 0x08 if track.subcode is not None else 0,
            0x10 | control, 0, track.number, 0, 0, 0, 0, minutes, seconds, frames,
            0 if dvd else extras_offset + index * 8, stored, track.lba, len(data), 1, footer_offset,
        ))
        extras += struct.pack('<II', track.pregap, sectors)
        if track.subcode is None:
            data += track.data
        else:
            for sector in range(sectors):
                data += track.data[sector * sector_size:(sector + 1) * sector_size]
                data += track.subcode[sector * SUBCODE_SIZE:(sector + 1) * SUBCODE_SIZE]
    file_name = data_file.encode('utf-16-le') + b'\0\0' if wide else data_file.encode('ascii') + b'\0'
    footer = struct.pack('<II8x', name_offset, int(wide))
    mds = directory / f'{name}.mds'
    mds.write_bytes(bytes(header) + session + b''.join(blocks) + extras + footer + file_name)
    stored_name = name + data_file[1:] if data_file.startswith('*.') else data_file
    (directory / stored_name).write_bytes(bytes(data))
    return mds


def _nrg_chunk(tag: bytes, data: bytes) -> bytes:
    return tag + struct.pack('>I', len(data)) + data


def _bcd(value: int) -> int:
    return value // 10 * 16 + value % 10


def write_nrg(directory: Path, tracks: Sequence[DescriptorTrack], *, name: str = 'disc') -> Path:
    '''Write a version 2 disc-at-once NRG image of `tracks` and return its path.

       Pregaps are written as zero bytes before each track, and given an INDEX 00 entry in the CUEX chunk.'''
    data = bytearray()
    cue = [struct.pack('>BBBxi', 0x41, 0, 0, -150)]
    dao = []
    for track in tracks:
        control = 0x01 if track.mode == 'AUDIO' else 0x41
        pregap = len(data)
        data += bytes(track.pregap * track.sector_size)
        start = len(data)
        data += track.data
        if track.pregap:
            cue.append(struct.pack('>BBBxi', control, _bcd(track.number), 0, track.lba - track.pregap))
        cue.append(struct.pack('>BBBxi', control, _bcd(track.number), 1, track.lba))
        dao.append(struct.pack(
            '>12xHBBHQQQ', track.sector_size, _NRG_MODES[track.mode, track.sector_size], 0, 1, pregap, start, len(data),
        ))
    last = tracks[-1]
    cue.append(struct.pack('>BBBxi', 0x01, 0xAA, 1, last.lba + len(last.data) // last.sector_size))
    sessions = [sum(1 for track in tracks if track.session == session) for session in sorted({track.session for track in tracks})]
    chunks = (
        _nrg_chunk(b'CUEX', b''.join(cue))
        + _nrg_chunk(b'DAOX', struct.pack('>I16xBB', 0, tracks[0].number, last.number) + b''.join(dao))
        + b''.join(_nrg_chunk(b'SINF', struct.pack('>I', count)) for count in sessions)
        + _nrg_chunk(b'MTYP', struct.pack('>I', _NRG_CD)) + _nrg_chunk(b'END!', b'')
    )
    nrg = directory / f'{name}.nrg'
    nrg.write_bytes(bytes(data) + chunks + struct.pack('>4sQ', b'NER5', len(data)))
    return nrg


def tracks_from_cue(cue: Path) -> tuple[DescriptorTrack, ...]:
    '''The tracks of a BIN/CUE image as read by frit.core.rom.optical.base.load_cue(), with pregaps filling gaps between them.'''
    with open_file(cue) as opened:
        source = load_cue(opened)
        tracks = []
        end = 0
        for track, lba in zip(source.tracks, source.lbas, strict=True):
            track.seek(0)
            data = track.read()
            mode = 'AUDIO' if track.track_type is CUETrackType.AUDIO else 'MODE1' if track.track_type.value.startswith('MODE1') else 'MODE2'
            tracks.append(DescriptorTrack(
                number=track.number, mode=mode, data=data, lba=lba, pregap=lba - end, sector_size=track.sector_size,
            ))
            end = lba + len(data) // track.sector_size
    return tuple(tracks)


def convert_cue(cue: Path, *, name: str | None = None) -> tuple[Path, Path]:
    '''Write CloneCD and MDS/MDF images holding the tracks of a BIN/CUE image next to it, returning the CCD and MDS paths.'''
    tracks = tracks_from_cue(cue)
    assert all(track.sector_size == RAW_SECTOR for track in tracks)
    stem = cue.stem if name is None else name
    return write_ccd(cue.parent, tracks, name=stem), write_mds(cue.parent, tracks, name=stem)


def check_descriptor_formats(
    cue: Path, cue_format: type[OpticalROM], ccd_format: type[OpticalROM], mds_format: type[OpticalROM], *, ra_hash: bool = False,
    nrg_format: type[OpticalROM] | None = None,
) -> None:
    '''Check that CloneCD and MDS/MDF images converted from a BIN/CUE image match their formats and describe the same disc.

       If `nrg_format` is given, an NRG image converted from the BIN/CUE image is checked the same way. The libretro ID
       of each is the CRC32 of the descriptor or image file, as RetroArch identifies files that it does not read as
       disc images. The RetroAchievements hash is the same as that of the BIN/CUE image if `ra_hash`, and otherwise
       not supported.'''
    expected = cue_format(cue)
    ccd, mds = convert_cue(cue)
    images: list[tuple[Path, type[OpticalROM], str | None]] = [
        (ccd, ccd_format, f'{cue.stem}.img'), (mds, mds_format, f'{cue.stem}.mdf'),
    ]
    if nrg_format is not None:
        images.append((write_nrg(cue.parent, tracks_from_cue(cue), name=cue.stem), nrg_format, None))

    for path, fmt, data_file in images:
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        with open_file(path) as opened:
            assert fmt.file_match(opened) is FormatMatch.FULL_MATCH

        rom = fmt(path)
        ignored = {'path': None, 'format': None, 'hashes': None}
        assert rom.info | ignored == expected.info | ignored
        assert rom.media == expected.media
        assert rom._disc_source is not None
        if data_file is None:
            assert 'file01' not in rom
        else:
            assert list(rom._disc_source.files) == [data_file]
            if 'file01' in expected:
                assert rom['file01'].name == data_file
        assert sorted(key for key in rom if not key.startswith('file')) == sorted(key for key in expected if not key.startswith('file'))
        for key in rom:
            if key.startswith('track'):
                assert _contents(rom[key]) == _contents(expected[key])
        assert rom.hashes['retroachievements_hash'] == (expected.hashes['retroachievements_hash'] if ra_hash else 'Not Supported')
        assert rom.hashes['libretro_crc'] == f'{zlib.crc32(path.read_bytes()):08X}|crc'


def _contents(part: ROMPart) -> bytes:
    part.seek(0)
    return part.read()
