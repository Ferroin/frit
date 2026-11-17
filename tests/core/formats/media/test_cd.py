# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CD-based generic optical media formats.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file',
    'frit.core.formats.media',
    'frit.core.registry',
    'frit.core.rom.optical',
    'frit.core.types.format',
    'pytest',
    'tests.core.formats.media._builder',
    'typing',
    'zipfile',
)

from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest

from frit.core.file import open_file
from frit.core.formats.media import (AUDIO_CD, CDEG, CDEGCHD, CDEGCUE, CDG, CDGCHD, CDGCUE, ENHANCED_CD, PHOTO_CD,
                                     SUPER_VIDEO_CD, VIDEO_CD, AudioCDCHD, AudioCDCUE, EnhancedCDCHD, EnhancedCDCUE,
                                     PhotoCDCHD, PhotoCDCUE, SuperVideoCDCHD, SuperVideoCDCUE, VideoCDCHD, VideoCDCUE)
from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom.optical import OpticalMedia
from frit.core.types.format import FormatMatch, InvalidFormat

from ._builder import CHD_FRAME_SIZE, RAW_SECTOR_SIZE, build_cd_chd, build_iso9660, write_cue

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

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
        assert cue_fmt.META.priority == 500
        assert chd_fmt.META.priority == 500
        assert cue_fmt.META.fallback is False
        assert chd_fmt.META.fallback is False
        assert cue_fmt.META.platform == platform
        assert chd_fmt.META.platform == platform
        assert set(compound.formats) == {cue_fmt, chd_fmt}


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

    for path, fmt, bad_fmt in ((cue, expected_cue, other_cue), (chd, expected_chd, other_chd)):
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        assert bad_fmt.file_match(path) is FormatMatch.BAD_STRUCTURE
        assert AudioCDCUE.file_match(path) is FormatMatch.BAD_STRUCTURE
        assert AudioCDCHD.file_match(path) is FormatMatch.BAD_STRUCTURE
        rom = fmt(path)
        assert rom.media is OpticalMedia.CD
        assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]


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
