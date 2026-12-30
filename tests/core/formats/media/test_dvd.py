# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for DVD Video disc image formats.'''

from typing import TYPE_CHECKING
lazy import zlib

lazy from zipfile import ZipFile

import pytest

from frit.core.formats.media import DVD_VIDEO, DVDVideoCHD, DVDVideoCHDCD, DVDVideoCUE, DVDVideoISO, DVDVideoMDS
lazy from frit.core.file import open_file
lazy from frit.core.formats.media.dvd import DVDVideoISZ, DVDVideoTOC
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.disc_descriptors import DescriptorTrack, write_iso_toc, write_mds
lazy from tests.helpers import canonical_files
lazy from tests.isz_images import check_isz_libretro_id
lazy from tests.upstream_ids import check_bare_image_ids, check_ids, check_libretro_id, retroarch_single_track_id

lazy from ._builder import build_cd_chd, build_dvd_chd, build_iso9660, write_cue

if TYPE_CHECKING:
    from pathlib import Path


def _ifo(region_mask: int = 0x00, *, magic: bytes = b'DVDVIDEO-VMG') -> bytes:
    data = bytearray(0x40)
    data[:len(magic)] = magic
    data[0x23] = region_mask
    return bytes(data)


def _write_dvd(tmp_path: Path, kind: str, data: bytes) -> Path:
    if kind == 'iso':
        path = tmp_path / 'movie.iso'
        path.write_bytes(data)
        return path
    if kind == 'chd':
        path = tmp_path / 'movie.chd'
        path.write_bytes(build_dvd_chd(data))
        return path
    if kind == 'chd-cd':
        path = tmp_path / 'movie.chd'
        path.write_bytes(build_cd_chd([('MODE1', 'NONE', data, None)]))
        return path
    return write_cue(tmp_path, [('MODE1/2048', data)])


@pytest.mark.parametrize('kind,fmt', (
    ('cue', DVDVideoCUE),
    ('chd', DVDVideoCHD),
    ('chd-cd', DVDVideoCHDCD),
    ('iso', DVDVideoISO),
))
def test_dvd_video_formats(tmp_path: Path, kind: str, fmt: type[DVDVideoCUE | DVDVideoCHD | DVDVideoCHDCD | DVDVideoISO]) -> None:
    assert fmt.META.priority == 700
    assert fmt.META.fallback is False
    assert fmt in DVD_VIDEO.formats

    iso = build_iso9660({'VIDEO_TS/VIDEO_TS.IFO': _ifo(0xfe)})
    path = _write_dvd(tmp_path, kind, iso)

    assert fmt.file_match(path) is FormatMatch.FULL_MATCH
    with open_file(path) as opened:
        assert fmt.file_match(opened) is FormatMatch.FULL_MATCH

    rom = fmt(path)
    assert rom.META.platform == 'DVD Video'
    assert rom.media is OpticalMedia.DVD_5
    assert rom.serial is None
    assert rom['fs0'] is rom['track01']
    assert rom.info['regions'] == (1,)
    assert canonical_files(rom) == {'chd': {'.iso': iso}, 'chd-cd': {'.bin': iso}}.get(kind)
    check_libretro_id(rom, retroarch_single_track_id(kind, path, iso))
    assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]


@pytest.mark.parametrize('mask,expected', (
    (0x00, (1, 2, 3, 4, 5, 6, 7, 8)),
    (0xfe, (1,)),
    (0xfc, (1, 2)),
    (0xff, ()),
))
def test_dvd_video_regions(tmp_path: Path, mask: int, expected: tuple[int, ...]) -> None:
    iso = build_iso9660({'VIDEO_TS/VIDEO_TS.IFO': _ifo(mask)})
    path = _write_dvd(tmp_path, 'iso', iso)
    assert DVDVideoISO(path).info['regions'] == expected


@pytest.mark.parametrize('files', (
    {'OTHER/FILE.TXT': b'hello'},
    {'VIDEO_TS': b'not-a-directory'},
    {'VIDEO_TS/VIDEO_TS.IFO': _ifo(magic=b'INVALIDMAGIC')},
    {'VIDEO_TS/VIDEO_TS.IFO': b'SHORT'},
))
def test_dvd_video_invalid(tmp_path: Path, files: dict[str, bytes]) -> None:
    path = _write_dvd(tmp_path, 'iso', build_iso9660(files))
    assert DVDVideoISO.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        DVDVideoISO(path)


def test_dvd_video_edge_cases(tmp_path: Path) -> None:
    # Undetectable archive
    archive = tmp_path / 'empty.zip'
    with ZipFile(archive, 'w') as zf:
        zf.writestr('readme.txt', b'not a disc')
    assert DVDVideoISO.file_match(archive) is FormatMatch.UNDETECTABLE

    # Empty ISO rejected
    empty_iso = tmp_path / 'empty.iso'
    empty_iso.write_bytes(b'')
    assert DVDVideoISO.file_match(empty_iso) is FormatMatch.BAD_STRUCTURE

    # Non-CHD file for DVDVideoCHD
    bad_chd = tmp_path / 'bad.chd'
    bad_chd.write_bytes(b'NOTACHD!')
    assert DVDVideoCHD.file_match(bad_chd) is FormatMatch.BAD_STRUCTURE

    # Directory named VIDEO_TS.IFO (path names a directory)
    dir_ifo = build_iso9660({'VIDEO_TS/VIDEO_TS.IFO/SUB': b'x'})
    assert DVDVideoISO.file_match(_write_dvd(tmp_path, 'iso', dir_ifo)) is FormatMatch.BAD_STRUCTURE

    # No filesystem at all
    no_fs = tmp_path / 'nofs.iso'
    no_fs.write_bytes(bytes(20 * 2048))
    assert DVDVideoISO.file_match(no_fs) is FormatMatch.BAD_STRUCTURE

    # Multi-track CUE rejected
    cue = write_cue(tmp_path, [('MODE1/2048', build_iso9660({'VIDEO_TS/VIDEO_TS.IFO': _ifo()})), ('AUDIO', bytes(4 * 2352))])
    assert DVDVideoCUE.file_match(cue) is FormatMatch.BAD_STRUCTURE

    # Hash data access
    iso = _write_dvd(tmp_path, 'iso', build_iso9660({'VIDEO_TS/VIDEO_TS.IFO': _ifo()}))
    assert DVDVideoISO(iso).hashes['sha1']


def test_dvd_video_mds(tmp_path: Path) -> None:
    '''MDS files recording a DVD holding a DVD Video filesystem are DVD Video discs, and those recording a CD are not.'''
    iso = build_iso9660({'VIDEO_TS/VIDEO_TS.IFO': _ifo(0xfe)})
    mds = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=iso, lba=0, sector_size=2048),), name='movie', dvd=True)

    assert DVDVideoMDS in DVD_VIDEO.formats
    assert DVDVideoMDS.file_match(mds) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(mds) == [(DVDVideoMDS, FormatMatch.FULL_MATCH)]
    rom = DVDVideoMDS(mds)
    assert rom.media is OpticalMedia.DVD_5
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(mds.read_bytes()):08X}|crc'

    cd = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=iso, lba=0, sector_size=2048),), name='cd')
    assert DVDVideoMDS.file_match(cd) is FormatMatch.BAD_STRUCTURE


def test_toc(tmp_path: Path) -> None:
    '''RetroArch identifies DVD-Video images described by TOC files, which it does not read as disc images, by the CRC32 of the TOC file.'''
    path = write_iso_toc(tmp_path, build_iso9660({'VIDEO_TS/VIDEO_TS.IFO': _ifo(0xfe)}))
    assert DVDVideoTOC.file_match(path) is FormatMatch.FULL_MATCH
    check_ids(DVDVideoTOC(path), path.read_bytes())


def test_isz_libretro_id(tmp_path: Path) -> None:
    '''RetroArch does not decode ISZ images, and identifies them by the CRC32 of the file. The derived ID is that of the disc.'''
    check_isz_libretro_id(DVDVideoISZ, tmp_path, build_iso9660({'VIDEO_TS/VIDEO_TS.IFO': _ifo()}), serial=None)


def test_bare_image_libretro_id(tmp_path: Path) -> None:
    '''RetroArch identifies ISO images only by serial number, and images with other extensions by the CRC32 of the file.'''
    check_bare_image_ids(DVDVideoISO, tmp_path, build_iso9660({'VIDEO_TS/VIDEO_TS.IFO': _ifo()}))
