# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CD-based generic optical media formats.'''

from dataclasses import replace
from typing import TYPE_CHECKING, cast
lazy import zlib

lazy from zipfile import ZipFile

import pytest

from frit.core.formats.media import (
    AUDIO_CD,
    CDEG,
    CDEGCCD,
    CDEGCHD,
    CDEGCUE,
    CDEGMDS,
    CDG,
    CDGCCD,
    CDGCHD,
    CDGCUE,
    CDGMDS,
    ENHANCED_CD,
    PHOTO_CD,
    SUPER_VIDEO_CD,
    VIDEO_CD,
    AudioCDCCD,
    AudioCDCHD,
    AudioCDCUE,
    EnhancedCDCHD,
    EnhancedCDCUE,
    PhotoCDCHD,
    PhotoCDCUE,
    SuperVideoCDCHD,
    SuperVideoCDCUE,
    VideoCDCHD,
    VideoCDCUE,
)
lazy from frit.core.file import open_file
lazy from frit.core.file.container.zip import Zip
lazy from frit.core.formats.media import cd
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.hash import ContainerHash, RecordedDigest, set_verify_recorded_hashes
lazy from frit.core.rom.optical.base import OpticalMedia, disc_track_stream
lazy from frit.core.rom.optical.cue import CUETrack, CUETrackType
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.rom.optical.chd.builder import build_legacy, cht2, compressed_hunk
lazy from tests.disc_descriptors import DescriptorTrack, check_descriptor_formats, write_ccd, write_mds, write_nrg, write_toc
lazy from tests.helpers import LockCheckedStream, canonical_files
lazy from tests.upstream_ids import check_libretro_id, retroarch_chd_crc, retroarch_cue_crc

lazy from ._builder import CHD_FRAME_SIZE, RAW_SECTOR_SIZE, build_cd_chd, build_iso9660, write_cue

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.core.formats.media.cd import _CDMediaDisc

_ALL_CD_FORMATS: Final = (
    (AudioCDCUE, AudioCDCHD, AUDIO_CD, 'Audio CD'),
    (CDGCUE, CDGCHD, CDG, 'CD+G'),
    (CDEGCUE, CDEGCHD, CDEG, 'CD+EG'),
    (VideoCDCUE, VideoCDCHD, VIDEO_CD, 'Video CD'),
    (SuperVideoCDCUE, SuperVideoCDCHD, SUPER_VIDEO_CD, 'Super Video CD'),
    (PhotoCDCUE, PhotoCDCHD, PHOTO_CD, 'Photo CD'),
    (EnhancedCDCUE, EnhancedCDCHD, ENHANCED_CD, 'Enhanced CD'),
)


def _subcode_pack(*, mode: int, item: int) -> bytes:
    pack = bytearray(24)
    pack[0] = ((mode & 0x07) << 3) | (item & 0x07)
    return bytes(pack)


def _cdg_sector(audio: bytes, *, mode: int, item: int) -> bytes:
    sub = _subcode_pack(mode=mode, item=item) * 4
    return audio + sub


def _mode2_raw_from_iso(iso: bytes) -> bytes:
    return b''.join(
        b'\x00' + b'\xff' * 10 + b'\x00\x00\x02\x00\x02' + bytes(8) + iso[off:off + 2048] + bytes(280)
        for off in range(0, len(iso), 2048)
    )


def test_cd_format_metadata() -> None:
    for cue_fmt, chd_fmt, compound, platform in _ALL_CD_FORMATS:
        assert cue_fmt.META.priority == 700
        assert chd_fmt.META.priority == 700
        assert cue_fmt.META.fallback is False
        assert chd_fmt.META.fallback is False
        assert cue_fmt.META.platform == platform
        assert chd_fmt.META.platform == platform
        assert {cue_fmt, chd_fmt} < set(compound.formats)


def test_audio_cd(tmp_path: Path) -> None:
    audio = bytes(4 * RAW_SECTOR_SIZE)
    cue = write_cue(tmp_path, [('AUDIO', audio), ('AUDIO', audio)])
    chd = tmp_path / 'audio.chd'
    chd.write_bytes(build_cd_chd([('AUDIO', 'NONE', audio, None), ('AUDIO', 'NONE', audio, None)]))

    for path, fmt in ((cue, AudioCDCUE), (chd, AudioCDCHD)):
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        with open_file(path) as opened:
            assert fmt.file_match(opened) is FormatMatch.FULL_MATCH
        rom = fmt(path)
        assert rom.media is OpticalMedia.CD
        assert rom.serial is None
        # RetroArch finds no data track to identify the disc by.
        check_libretro_id(rom, None)
        assert rom.disc_regions['whole_disc'] == (rom['track01'], rom['track02'])
        assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]


@pytest.mark.parametrize('mode,item,expected_cue,expected_chd,other_cue,other_chd', (
    (1, 1, CDGCUE, CDGCHD, CDEGCUE, CDEGCHD),
    (2, 1, CDEGCUE, CDEGCHD, CDGCUE, CDGCHD),
))
def test_cdg_and_cdeg(
    tmp_path: Path,
    mode: int,
    item: int,
    expected_cue: type[CDGCUE | CDEGCUE],
    expected_chd: type[CDGCHD | CDEGCHD],
    other_cue: type[CDGCUE | CDEGCUE],
    other_chd: type[CDGCHD | CDEGCHD],
) -> None:
    audio = bytes(4 * RAW_SECTOR_SIZE)
    sub = (_subcode_pack(mode=mode, item=item) * 4) * 4
    cdg_bin = b''.join(_cdg_sector(bytes(RAW_SECTOR_SIZE), mode=mode, item=item) for _ in range(4))
    assert len(cdg_bin) == 4 * CHD_FRAME_SIZE

    cue = write_cue(tmp_path, [('AUDIO', audio), ('CDG', cdg_bin)])
    chd = tmp_path / 'karaoke.chd'
    chd.write_bytes(build_cd_chd([('AUDIO', 'NONE', audio, None), ('AUDIO', 'RW', audio, sub)]))

    exported = tmp_path / 'export.cue'
    expected_cue.convert(expected_chd(chd), exported)
    assert (tmp_path / 'export (Track 02).bin').read_bytes() == cdg_bin
    assert expected_cue.file_match(exported) is FormatMatch.FULL_MATCH

    for path, fmt, bad_fmt in ((cue, expected_cue, other_cue), (chd, expected_chd, other_chd)):
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        assert bad_fmt.file_match(path) is FormatMatch.BAD_STRUCTURE
        assert AudioCDCUE.file_match(path) is FormatMatch.BAD_STRUCTURE
        assert AudioCDCHD.file_match(path) is FormatMatch.BAD_STRUCTURE
        rom = fmt(path)
        assert rom.media is OpticalMedia.CD
        # RetroArch reads the CDG track of the BIN/CUE image as a data track, but finds none in the CHD image.
        check_libretro_id(rom, retroarch_cue_crc(cue) if path == cue else retroarch_chd_crc([('AUDIO', audio), ('AUDIO', audio)]))
        assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]

    # The type `RW` does not promise raw subcode.
    assert expected_chd(chd).canonical_data is None
    chd.write_bytes(build_cd_chd([('AUDIO', 'NONE', audio, None), ('AUDIO', 'RW_RAW', audio, sub)]))
    rom = expected_chd(chd)
    # The track without subcode is an ordinary audio track, and the other one is the same as in the BIN/CUE image.
    assert canonical_files(rom) == {' (Track 1).bin': audio, ' (Track 2).bin': cdg_bin}
    assert rom.canonical_data is not None and rom.canonical_data.sheets == ('.cue',)
    assert [(view.name, view.data.size) for view in rom.match_views] == [
        ('karaoke.chd', chd.stat().st_size), ('track01.bin', len(audio)), ('track02.bin', len(audio)), ('track02-cdg.bin', len(cdg_bin)),
    ]
    assert expected_cue(cue).canonical_data is None


@pytest.mark.parametrize(('subtypes', 'exact'), ((('RW_RAW', 'RW_RAW'), True), (('RW', 'RW'), False), (('RW_RAW', 'RW'), False)))
def test_cdg_canonical_data(subtypes: tuple[str, str], exact: bool, tmp_path: Path) -> None:
    '''CD+G images MUST only have canonical data if all of their subcode is raw, and it MUST be what `frit rom convert` writes.'''
    tracks: list[tuple[str, str, bytes, bytes | None]] = []

    for number, subtype in enumerate(subtypes, 1):
        audio = bytes((number * index) & 0xff for index in range(4 * RAW_SECTOR_SIZE))
        # The packs differ, so that a wrong order would be noticed.
        subcode = b''.join(_subcode_pack(mode=1, item=1)[:4] + bytes((number * 16 + index,)) + bytes(19) for index in range(16))
        tracks.append(('AUDIO', subtype, audio, subcode))

    chd = tmp_path / 'karaoke.chd'
    chd.write_bytes(build_cd_chd(tracks))
    rom = CDGCHD(chd)

    if not exact:
        assert rom.canonical_data is None
        return

    CDGCUE.convert(rom, tmp_path / 'karaoke.cue')
    files = canonical_files(rom)
    assert files == {f' (Track {number}).bin': (tmp_path / f'karaoke (Track {number:02}).bin').read_bytes() for number in (1, 2)}
    assert {len(data) for data in files.values()} == {4 * CHD_FRAME_SIZE}


def test_graphics_lock_streams() -> None:
    '''The streams of a track and its subcode are shared with other views, so they MUST be locked while they are read.'''
    audio, subcode = bytes(range(256)) * (2 * RAW_SECTOR_SIZE // 256) + bytes(96), bytes(range(96)) * 2
    track = CUETrack(LockCheckedStream(audio), start=0, size=2 * RAW_SECTOR_SIZE, number=1, track_type=CUETrackType.AUDIO)
    graphics = disc_track_stream(cd._graphics_track(track, LockCheckedStream(subcode)))
    assert graphics.read() == b''.join(
        audio[index * RAW_SECTOR_SIZE:(index + 1) * RAW_SECTOR_SIZE] + subcode[index * 96:(index + 1) * 96] for index in range(2)
    )


def test_cdg_dropped_pregap(tmp_path: Path) -> None:
    '''CD+G images that lack a pregap MUST NOT have canonical data.'''
    subcode = _subcode_pack(mode=1, item=1) * 4
    data = b''.join(bytes(RAW_SECTOR_SIZE) + subcode for _ in range(4))
    chd = tmp_path / 'karaoke.chd'
    chd.write_bytes(build_legacy(4, hunk_bytes=len(data), hunks=(compressed_hunk(data),), metadata=(
        cht2(1, 'AUDIO', 4, subtype='RW_RAW', pregap=2, pgtype='VMODE1'),
    )))
    rom = CDGCHD(chd)
    assert (len(rom.match_views), rom.canonical_data) == (3, None)


@pytest.mark.parametrize('files,cue_fmt,chd_fmt', (
    ({'VCD/INFO.VCD': b'VIDEO_VCD', 'VCD/ENTRIES.VCD': b'ENTRIES'}, VideoCDCUE, VideoCDCHD),
    ({'SVCD/INFO.SVD': b'SUPERVCD', 'SVCD/ENTRIES.SVD': b'ENTRIES'}, SuperVideoCDCUE, SuperVideoCDCHD),
    ({'PHOTO_CD/INFO.PCD': b'PCD_IPI'}, PhotoCDCUE, PhotoCDCHD),
))
def test_filesystem_cd_formats(
    tmp_path: Path,
    files: dict[str, bytes],
    cue_fmt: type[VideoCDCUE | SuperVideoCDCUE | PhotoCDCUE],
    chd_fmt: type[VideoCDCHD | SuperVideoCDCHD | PhotoCDCHD],
) -> None:
    iso = build_iso9660(files)
    raw = _mode2_raw_from_iso(iso)
    audio = bytes(4 * RAW_SECTOR_SIZE)

    cue = write_cue(tmp_path, [('MODE2/2352', raw), ('AUDIO', audio)])
    chd = tmp_path / 'media.chd'
    chd.write_bytes(build_cd_chd([('MODE2_RAW', 'NONE', raw, None), ('AUDIO', 'NONE', audio, None)]))

    for path, fmt in ((cue, cue_fmt), (chd, chd_fmt)):
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        rom = fmt(path)
        assert rom.media is OpticalMedia.CD
        assert rom['fs0'] is rom['track01']
        assert rom.disc_regions['whole_disc'] == (rom['track01'], rom['track02'])
        check_libretro_id(rom, retroarch_cue_crc(cue) if path == cue else retroarch_chd_crc([('MODE2_RAW', raw), ('AUDIO', audio)]))
        assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]


def test_enhanced_cd(tmp_path: Path) -> None:
    audio = bytes(4 * RAW_SECTOR_SIZE)
    iso = build_iso9660({'README.TXT': b'Bonus content'})

    cue = write_cue(tmp_path, [('AUDIO', audio), ('MODE1/2048', iso)])
    chd = tmp_path / 'enhanced.chd'
    chd.write_bytes(build_cd_chd([('AUDIO', 'NONE', audio, None), ('MODE1', 'NONE', iso, None)]))

    for path, fmt in ((cue, EnhancedCDCUE), (chd, EnhancedCDCHD)):
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        rom = fmt(path)
        assert rom.media is OpticalMedia.CD
        assert rom['fs0'] is rom['track02']
        check_libretro_id(rom, retroarch_cue_crc(cue) if path == cue else retroarch_chd_crc([('AUDIO', audio), ('MODE1', iso)]))
        assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]


def test_enhanced_cd_non_fs_data_track(tmp_path: Path) -> None:
    audio = bytes(4 * RAW_SECTOR_SIZE)
    raw_data = bytes(4 * 2048)
    cue = write_cue(tmp_path, [('AUDIO', audio), ('MODE1/2048', raw_data)])
    rom = EnhancedCDCUE(cue)
    assert 'fs0' not in rom
    assert 'track02' in rom


def test_enhanced_cd_rejects_mixed_mode(tmp_path: Path) -> None:
    audio = bytes(4 * RAW_SECTOR_SIZE)
    iso = build_iso9660({'GAME.BIN': b'data'})
    cue = write_cue(tmp_path, [('MODE1/2048', iso), ('AUDIO', audio)])
    assert EnhancedCDCUE.file_match(cue) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        EnhancedCDCUE(cue)


def test_cd_edge_cases(tmp_path: Path) -> None:
    audio = bytes(4 * RAW_SECTOR_SIZE)
    iso = build_iso9660({'VCD/INFO.VCD': b'VCD', 'VCD/ENTRIES.VCD': b'ENT'})
    raw_mode1 = bytes(4 * 2048)

    # Undetectable archive
    archive = tmp_path / 'empty.zip'
    with ZipFile(archive, 'w') as zf:
        zf.writestr('readme.txt', b'not a disc')
    assert AudioCDCUE.file_match(archive) is FormatMatch.UNDETECTABLE

    # Structure match with wrong extension
    cue = write_cue(tmp_path, [('AUDIO', audio)], cue_name='audio.txt')
    assert AudioCDCUE.file_match(cue) is FormatMatch.STRUCTURE_MATCH

    # Hash data access
    cue = write_cue(tmp_path, [('AUDIO', audio)])
    rom = AudioCDCUE(cue)
    assert rom.hashes['sha1']

    # VCD rejects non-data track 1 and unexpected MODE1 track after track 1
    assert VideoCDCUE.file_match(cue) is FormatMatch.BAD_STRUCTURE
    bad_vcd_cue = write_cue(tmp_path, [('MODE2/2352', _mode2_raw_from_iso(iso)), ('MODE1/2048', raw_mode1)], cue_name='bad_vcd.cue')
    assert VideoCDCUE.file_match(bad_vcd_cue) is FormatMatch.BAD_STRUCTURE

    # Enhanced CD rejects < 2 tracks
    one_track_cue = write_cue(tmp_path, [('AUDIO', audio)], cue_name='one.cue')
    assert EnhancedCDCUE.file_match(one_track_cue) is FormatMatch.BAD_STRUCTURE


def _mode1_raw_from_iso(iso: bytes) -> bytes:
    return b''.join(b'\x00' + b'\xff' * 10 + b'\x00\x00\x02\x00\x01' + iso[off:off + 2048] + bytes(288) for off in range(0, len(iso), 2048))


def _descriptor_tracks(kind: str) -> list[tuple[str, bytes]]:
    '''The tracks of a BIN/CUE image of each kind of disc converted to CloneCD and MDS/MDF images.'''
    audio = ('AUDIO', bytes(4 * RAW_SECTOR_SIZE))
    files = {
        'vcd': {'VCD/INFO.VCD': b'VIDEO_VCD', 'VCD/ENTRIES.VCD': b'ENTRIES'},
        'svcd': {'SVCD/INFO.SVD': b'SUPERVCD', 'SVCD/ENTRIES.SVD': b'ENTRIES'},
        'pcd': {'PHOTO_CD/INFO.PCD': b'PCD_IPI'},
    }
    if kind == 'audio':
        return [audio, audio]
    if kind == 'enhanced':
        return [audio, ('MODE1/2352', _mode1_raw_from_iso(build_iso9660({'README.TXT': b'Bonus content'})))]
    return [('MODE2/2352', _mode2_raw_from_iso(build_iso9660(files[kind]))), audio]


@pytest.mark.parametrize(('kind', 'prefix'), (
    ('audio', 'AudioCD'), ('vcd', 'VideoCD'), ('svcd', 'SuperVideoCD'), ('pcd', 'PhotoCD'), ('enhanced', 'EnhancedCD'),
))
def test_ccd_mds(tmp_path: Path, kind: str, prefix: str) -> None:
    '''CloneCD, MDS/MDF, NRG, and TOC images of a disc describe the same disc as its BIN/CUE image.'''
    cue_fmt, ccd_fmt, mds_fmt, nrg_fmt, toc_fmt = cast(
        'tuple[type[_CDMediaDisc], ...]', tuple(getattr(cd, prefix + suffix) for suffix in ('CUE', 'CCD', 'MDS', 'NRG', 'TOC')),
    )
    assert {ccd_fmt, mds_fmt, nrg_fmt, toc_fmt} < set(FORMAT_REGISTRY.compound[cue_fmt.META.id.rsplit('-', 1)[0]].formats)
    check_descriptor_formats(
        write_cue(tmp_path, _descriptor_tracks(kind)), cue_fmt, ccd_fmt, mds_fmt, nrg_format=nrg_fmt, toc_format=toc_fmt,
    )


def _linear(interleaved: bytes) -> bytes:
    '''Subcode data with 12 bytes for each of the P through W channels, as stored in CloneCD SUB files.'''
    result = bytearray()
    for base in range(0, len(interleaved), 96):
        for channel in range(8):
            for byte in range(12):
                value = 0
                for bit in range(8):
                    value |= ((interleaved[base + byte * 8 + bit] >> (7 - channel)) & 1) << (7 - bit)
                result.append(value)
    return bytes(result)


@pytest.mark.parametrize(('mode', 'ccd_fmt', 'mds_fmt', 'other_ccd', 'other_mds'), (
    (1, CDGCCD, CDGMDS, CDEGCCD, CDEGMDS),
    (2, CDEGCCD, CDEGMDS, CDGCCD, CDGMDS),
))
def test_cdg_ccd_mds(
    tmp_path: Path, mode: int, ccd_fmt: type[_CDMediaDisc], mds_fmt: type[_CDMediaDisc], other_ccd: type[_CDMediaDisc],
    other_mds: type[_CDMediaDisc],
) -> None:
    '''Tracks whose subcode data holds R-W packs are CD+G or CD+EG tracks, and others are plain audio tracks.

       Subcode data with only P and Q channel data, as stored for every disc, does not make a disc a CD+G disc.'''
    audio = bytes(4 * RAW_SECTOR_SIZE)
    q_only = b'\x40' * 96 * 4
    graphics = (_subcode_pack(mode=mode, item=1) * 4) * 4
    tracks = (
        DescriptorTrack(number=1, mode='AUDIO', data=audio, lba=0, subcode=q_only),
        DescriptorTrack(number=2, mode='AUDIO', data=audio, lba=4, subcode=graphics),
    )
    ccd = write_ccd(tmp_path, tracks, name='karaoke', sub=_linear(q_only + graphics))
    mds = write_mds(tmp_path, tracks, name='karaoke')
    # A TOC file can only give subchannel data to a track by making it a CD+G track, so the first track has none.
    graphics_only = (replace(tracks[0], subcode=None), tracks[1])
    nrg = write_nrg(tmp_path, graphics_only, name='karaoke')
    toc = write_toc(tmp_path, graphics_only, name='karaoke')
    nrg_fmt, toc_fmt, other_nrg, other_toc = (
        (cd.CDEGNRG, cd.CDEGTOC, cd.CDGNRG, cd.CDGTOC) if mode == 2 else (cd.CDGNRG, cd.CDGTOC, cd.CDEGNRG, cd.CDEGTOC)
    )

    # RetroArch identifies NRG and TOC images, which it does not read as disc images, by the CRC32 of the file.
    for image, image_fmt, other_image_fmt in ((nrg, nrg_fmt, other_nrg), (toc, toc_fmt, other_toc)):
        assert image_fmt.file_match(image) is FormatMatch.FULL_MATCH
        assert other_image_fmt.file_match(image) is FormatMatch.BAD_STRUCTURE
        assert image_fmt(image).hashes['libretro_crc'] == f'{zlib.crc32(image.read_bytes()):08X}|crc'

    for path, fmt, other in ((ccd, ccd_fmt, other_ccd), (mds, mds_fmt, other_mds)):
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        assert other.file_match(path) is FormatMatch.BAD_STRUCTURE
        assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]
        assert fmt(path).hashes['libretro_crc'] == f'{zlib.crc32(path.read_bytes()):08X}|crc'

        sheet = tmp_path / f'export-{path.suffix[1:]}.cue'
        target = CDEGCUE if mode == 2 else CDGCUE
        target.convert(fmt(path), sheet)
        assert target.file_match(sheet) is FormatMatch.FULL_MATCH
        assert b'TRACK 01 AUDIO' in sheet.read_bytes()
        assert sheet.with_name(f'{sheet.stem} (Track 02).bin').read_bytes() == b''.join(
            bytes(RAW_SECTOR_SIZE) + graphics[i:i + 96] for i in range(0, len(graphics), 96)
        )

    # The SUB file of a CloneCD image is kept by CHD output.
    chd = tmp_path / 'export.chd'
    chd_fmt = CDEGCHD if mode == 2 else CDGCHD
    chd_fmt.convert(ccd_fmt(ccd), chd)
    assert chd_fmt.file_match(chd) is FormatMatch.FULL_MATCH

    (tmp_path / 'karaoke.sub').write_bytes(_linear(q_only * 2))
    assert AudioCDCCD(ccd).media is OpticalMedia.CD
    (tmp_path / 'karaoke.sub').unlink()
    assert AudioCDCCD(ccd).media is OpticalMedia.CD



@pytest.mark.parametrize('verify', (False, True))
def test_zipped_tracks_use_recorded_crc(verify: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Tracks stored unchanged as ZIP members MUST take their CRC32 from the archive, or verify it if requested.'''
    source = tmp_path / 'source'
    source.mkdir()
    cue = write_cue(source, [('AUDIO', bytes(4 * RAW_SECTOR_SIZE)), ('AUDIO', b'\x01' * (4 * RAW_SECTOR_SIZE))])
    archive = tmp_path / 'disc.zip'
    with ZipFile(archive, 'w') as zf:
        for path in sorted(source.iterdir()):
            zf.write(path, path.name)
    actual = {path.name: f'{zlib.crc32(path.read_bytes()):08x}' for path in source.iterdir()}
    # A recorded value that differs from the data shows where each reported value came from.
    monkeypatch.setattr(Zip, 'member_digests', lambda self, member: {'crc32': RecordedDigest(type='crc32', value='deadbeef')})

    set_verify_recorded_hashes(verify)
    try:
        rom = AudioCDCUE(archive / cue.name)
        components = {name: digests['crc32'] for name, digests in rom.hashes.components.items()}
        container = rom.hashes.container
    finally:
        set_verify_recorded_hashes(False)

    names = {'disc.cue': 'disc.cue', 'track01': 'track01.bin', 'track02': 'track02.bin'}
    assert components == {name: actual[member] if verify else 'deadbeef' for name, member in names.items()}
    assert container == {
        f'{member}:crc32': ContainerHash(type='crc32', value='deadbeef', valid=False if verify else None)
        for member in names.values()
    }
