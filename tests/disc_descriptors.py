# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Writers for synthetic CloneCD (CCD/IMG), Alcohol 120% (MDS/MDF), Nero (NRG), cdrdao (TOC), and DiscJuggler (CDI) disc
   images, shared between test modules.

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
   first chunk.

   TOC files follow the grammar of cdrdao's trackdb/TocParser.g, in which raw PCM audio is big-endian unless the
   `SWAP` modifier is given. DiscJuggler images follow the track tables described by psx-spx, holding the sectors of
   every track, including its pregap, followed by the descriptor and an 8-byte footer giving the image version and the
   size of the descriptor.'''

import re
import struct
import zlib

from dataclasses import dataclass
from typing import TYPE_CHECKING

lazy from frit.core.file import open_file
lazy from frit.core.rom.optical.base import load_cue
lazy from frit.core.rom.optical.cue import CUETrackType
lazy from frit.core.rom.optical.subchannel import sbi_data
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
_NRG_MODES: Final = frozendict({
    ('MODE1', 2048): 0x00, ('MODE1', RAW_SECTOR): 0x05, ('MODE2', RAW_SECTOR): 0x06, ('AUDIO', RAW_SECTOR): 0x07,
    ('MODE1', RAW_SECTOR + SUBCODE_SIZE): 0x0f, ('AUDIO', RAW_SECTOR + SUBCODE_SIZE): 0x10, ('MODE2', RAW_SECTOR + SUBCODE_SIZE): 0x11,
})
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


def cbn_image(data: bytes, *, header_size: int = 32, block_size: int = RAW_SECTOR, shift: int = 2) -> bytes:
    '''Compress a disc image to CBN format.

       The CISO v1 layout and stored-block flag are from PCSX ReARMed's handlecbin().'''
    count = (len(data) + block_size - 1) // block_size
    alignment = 1 << shift
    start = (header_size or 24) + (count + 1) * 4
    payload = bytearray(-start % alignment)
    offsets = []
    for index in range(count):
        sector_data = data[index * block_size:(index + 1) * block_size]
        flag = 0
        if index % 2 == 0:
            compressor = zlib.compressobj(wbits=-15)
            sector_data = compressor.compress(sector_data) + compressor.flush()
        else:
            flag = 1 << 31
        offsets.append(((start + len(payload)) >> shift) | flag)
        payload.extend(sector_data)
        payload.extend(bytes(-len(sector_data) % alignment))
    offsets.append((start + len(payload)) >> shift)
    header = struct.pack('<4sIQIBB2x', b'CISO', header_size, len(data), block_size, 1, shift)
    return header.ljust(header_size, b'\0') + struct.pack(f'<{len(offsets)}I', *offsets) + payload


def write_companion_cue(directory: Path) -> Path:
    '''Write a CUE sheet with one raw track, a CD-TEXT file it names, and an SBI file, and return the path of the sheet.

       The files are named `disc.cue`, `disc.bin`, `disc.cdt`, and `disc.sbi`.'''
    (directory / 'disc.bin').write_bytes(b'\x01' * RAW_SECTOR)
    (directory / 'disc.cdt').write_bytes(b'CD-TEXT packs')
    (directory / 'disc.sbi').write_bytes(sbi_data({0: bytes(range(10))}))
    cue = directory / 'disc.cue'
    cue.write_text('CDTEXTFILE "disc.cdt"\nFILE "disc.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n', encoding='ascii')
    return cue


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
    ccd.write_text('\r\n'.join(lines) + '\r\n', encoding='ascii', newline='')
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


def _stored_sectors(track: DescriptorTrack) -> bytes:
    '''The sectors of `track` as NRG and TOC images store them, each followed by its subchannel data if it has any.'''
    if track.subcode is None:
        return track.data
    size = track.sector_size
    return b''.join(
        track.data[sector * size:(sector + 1) * size] + track.subcode[sector * SUBCODE_SIZE:(sector + 1) * SUBCODE_SIZE]
        for sector in range(len(track.data) // size)
    )


def write_nrg(directory: Path, tracks: Sequence[DescriptorTrack], *, name: str = 'disc') -> Path:
    '''Write a version 2 disc-at-once NRG image of `tracks` and return its path.

       Pregaps are written as zero bytes before each track, and given an INDEX 00 entry in the CUEX chunk. Tracks with
       subchannel data are stored in the modes for raw sectors followed by 96 bytes of it.'''
    data = bytearray()
    cue = [struct.pack('>BBBxi', 0x41, 0, 0, -150)]
    dao = []
    for track in tracks:
        control = 0x01 if track.mode == 'AUDIO' else 0x41
        stored = track.sector_size + (SUBCODE_SIZE if track.subcode is not None else 0)
        pregap = len(data)
        data += bytes(track.pregap * stored)
        start = len(data)
        data += _stored_sectors(track)
        if track.pregap:
            cue.append(struct.pack('>BBBxi', control, _bcd(track.number), 0, track.lba - track.pregap))
        cue.append(struct.pack('>BBBxi', control, _bcd(track.number), 1, track.lba))
        dao.append(struct.pack('>12xHBBHQQQ', stored, _NRG_MODES[track.mode, stored], 0, 1, pregap, start, len(data)))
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


@dataclass(frozen=True, slots=True, kw_only=True)
class CDITrack:
    '''A track of a synthetic version 3.5 DiscJuggler image.

       `data` holds every sector of the track, including its pregap of `pregap` sectors, and `address` is the LBA of
       the start of its pregap plus 150. `mode` is 0 for audio, 1 for mode 1, and 2 for mode 2 tracks, and
       `read_mode` selects a sector size of 2048, 2336, 2352, 2368, or 2448 bytes. `extra_index` adds a third index
       one sector before the end of the track, and `text` gives the track a CD-Text block.'''
    data: bytes
    address: int
    mode: int = 0
    read_mode: int = 2
    pregap: int = 0
    extra_index: bool = False
    text: bytes = b''

    @property
    def total(self: CDITrack) -> int:
        return len(self.data) // (2048, 2336, 2352, 2368, 2448)[self.read_mode]


CDI_V35: Final = 0x8000_0006
CDI_MARK: Final = bytes.fromhex('000001000000ffffffff')


def cdi_image(sessions: Sequence[Sequence[CDITrack]]) -> bytes:
    '''Return a version 3.5 DiscJuggler image holding `sessions`, each a sequence of its tracks.'''
    # https://psx-spx.consoledev.net/dev/ps1/cdr/cdromfileformats/diskimages/#cdrom-disk-images-cdi-discjuggler
    descriptor = bytearray((len(sessions),))
    track_number = 0
    for session, tracks in enumerate(sessions):
        descriptor += bytes((0, len(tracks))) + bytes.fromhex('0000000000000001000000ffff')
        for track in tracks:
            filename = b'embedded-file.cdi'
            start = bytearray(0x30)
            start[:12] = b'\xff\xff' + CDI_MARK
            start[0xf:0x11] = bytes((sum(map(len, sessions)), len(filename)))
            start[0x2e:0x30] = b'\x98\0'
            descriptor += start[:0x11] + filename + start[0x11:]
            program = track.total - track.pregap
            if track.extra_index:
                descriptor += struct.pack('<HIII', 3, track.pregap, 1, program - 1)
            else:
                descriptor += struct.pack('<HII', 2, track.pregap, program)
            descriptor += struct.pack('<I', bool(track.text))
            if track.text:
                descriptor += bytes((len(track.text),)) + track.text + bytes(17)
            fields = bytearray(0xe4 - 0x36)
            struct.pack_into('<I', fields, 0x38 - 0x36, track.mode)
            struct.pack_into('<4I', fields, 0x40 - 0x36, session, track_number, track.address, track.total)
            struct.pack_into('<I', fields, 0x60 - 0x36, track.read_mode)
            struct.pack_into('<I', fields, 0x69 - 0x36, track.total)
            descriptor += fields
            track_number += 1
    data = b''.join(track.data for tracks in sessions for track in tracks)
    return data + descriptor + struct.pack('<II', CDI_V35, len(descriptor) + 8)


_CDI_MODES: Final = frozendict({'AUDIO': 0, 'MODE1': 1, 'MODE2': 2})


def write_cdi(directory: Path, tracks: Sequence[DescriptorTrack], *, name: str = 'disc') -> Path:
    '''Write a DiscJuggler image of `tracks`, which MUST hold raw sectors, and return its path.

       Pregaps are written as zero sectors at the start of each track.'''
    sessions = [
        [
            CDITrack(
                data=bytes(track.pregap * RAW_SECTOR) + track.data, address=track.lba - track.pregap + 150,
                mode=_CDI_MODES[track.mode], pregap=track.pregap,
            )
            for track in tracks if track.session == session
        ]
        for session in sorted({track.session for track in tracks})
    ]
    cdi = directory / f'{name}.cdi'
    cdi.write_bytes(cdi_image(sessions))
    return cdi


def _toc_length(sectors: int) -> str:
    minutes, rest = divmod(sectors, 75 * 60)
    seconds, frames = divmod(rest, 75)
    return f'{minutes:02}:{seconds:02}:{frames:02}'


def write_toc(directory: Path, tracks: Sequence[DescriptorTrack], *, name: str = 'disc') -> Path:
    '''Write a cdrdao TOC file of `tracks`, which MUST hold raw sectors, with their data in one BIN file, and return its path.

       Pregaps are not stored in the BIN file, and are given as `PREGAP` statements. Audio tracks hold little-endian PCM
       like BIN/CUE images, so they are given the `SWAP` modifier. Tracks with subchannel data are given the `RW_RAW`
       subchannel mode and stored with `DATAFILE`, as cdrdao requires, and each of their sectors is followed by 96 bytes
       of it.'''
    lines = ['CD_ROM_XA' if any(track.mode == 'MODE2' for track in tracks) else 'CD_ROM']
    offset = 0
    for track in tracks:
        length = _toc_length(len(track.data) // RAW_SECTOR)
        mode = track.mode if track.mode == 'AUDIO' else track.mode + '_RAW'
        lines.append(f'TRACK {mode}{" RW_RAW" if track.subcode is not None else ""}')
        if track.pregap:
            lines.append(f'PREGAP {_toc_length(track.pregap)}')
        if track.mode == 'AUDIO' and track.subcode is None:
            lines.append(f'AUDIOFILE "{name}.bin" SWAP #{offset} 0 {length}')
        else:
            lines.append(f'DATAFILE "{name}.bin" #{offset} {length}')
        offset += len(_stored_sectors(track))
    (directory / f'{name}.bin').write_bytes(b''.join(map(_stored_sectors, tracks)))
    toc = directory / f'{name}.toc'
    toc.write_text('\n'.join(lines) + '\n')
    return toc


def check_descriptor_formats(
    cue: Path, cue_format: type[OpticalROM], ccd_format: type[OpticalROM], mds_format: type[OpticalROM], *, ra_hash: bool = False,
    nrg_format: type[OpticalROM] | None = None, toc_format: type[OpticalROM] | None = None,
    cdi_format: type[OpticalROM] | None = None,
) -> None:
    '''Check that CloneCD and MDS/MDF images converted from a BIN/CUE image match their formats and describe the same disc.

       If `nrg_format`, `toc_format`, or `cdi_format` is given, an NRG, TOC, or DiscJuggler image converted from the
       BIN/CUE image is checked the same way. The libretro ID of each is the CRC32 of the descriptor or image file, as
       RetroArch's extension_to_file_type() in tasks/task_database.c does not read files with these extensions as disc
       images, and identifies them by the CRC32 of the file that was scanned. The RetroAchievements hash is the same
       as that of the BIN/CUE image if `ra_hash`, and otherwise not supported.'''
    expected = cue_format(cue)
    if ra_hash:
        assert re.fullmatch('[0-9a-f]{32}', expected.hashes['retroachievements_hash'])
    ccd, mds = convert_cue(cue)
    images: list[tuple[Path, type[OpticalROM], str | None]] = [
        (ccd, ccd_format, f'{cue.stem}.img'), (mds, mds_format, f'{cue.stem}.mdf'),
    ]
    if nrg_format is not None:
        images.append((write_nrg(cue.parent, tracks_from_cue(cue), name=cue.stem), nrg_format, None))
    if toc_format is not None:
        images.append((write_toc(cue.parent, tracks_from_cue(cue), name=f'{cue.stem}-toc'), toc_format, f'{cue.stem}-toc.bin'))
    if cdi_format is not None:
        images.append((write_cdi(cue.parent, tracks_from_cue(cue), name=cue.stem), cdi_format, None))

    for path, fmt, data_file in images:
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        with open_file(path) as opened:
            assert fmt.file_match(opened) is FormatMatch.FULL_MATCH

        rom = fmt(path)
        ignored = {'path': None, 'paths': None, 'format': None, 'hashes': None}
        assert rom.info | ignored == expected.info | ignored
        assert rom.media == expected.media
        # Nothing is known about how the program that wrote the image changed the data.
        assert rom.canonical_data is None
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


def write_iso_toc(directory: Path, data: bytes, *, name: str = 'disc') -> Path:
    '''Write a cdrdao TOC file describing a single mode 1 track of 2048-byte sectors holding `data`, and return its path.'''
    (directory / f'{name}.iso').write_bytes(data)
    toc = directory / f'{name}.toc'
    toc.write_text(f'CD_ROM\nTRACK MODE1\nDATAFILE "{name}.iso"\n')
    return toc
