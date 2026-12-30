# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for BD-Video disc image formats.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.media import BD_VIDEO, BDVideoCHD, BDVideoCHDCD, BDVideoCUE, BDVideoISO
lazy from frit.core.file import open_file
lazy from frit.core.formats.media.bd import BDVideoISZ, BDVideoTOC
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.disc_descriptors import write_iso_toc
lazy from tests.helpers import canonical_files
lazy from tests.isz_images import check_isz_libretro_id
lazy from tests.upstream_ids import check_bare_image_ids, check_ids, check_libretro_id, retroarch_single_track_id

lazy from ._builder import build_cd_chd, build_dvd_chd, build_iso9660, write_cue

if TYPE_CHECKING:
    from pathlib import Path


def _write_bd(tmp_path: Path, kind: str, data: bytes) -> Path:
    if kind == 'iso':
        path = tmp_path / 'bd.iso'
        path.write_bytes(data)
        return path
    if kind == 'chd':
        path = tmp_path / 'bd.chd'
        path.write_bytes(build_dvd_chd(data))
        return path
    if kind == 'chd-cd':
        path = tmp_path / 'bd.chd'
        path.write_bytes(build_cd_chd([('MODE1', 'NONE', data, None)]))
        return path
    return write_cue(tmp_path, [('MODE1/2048', data)])


@pytest.mark.parametrize('kind,fmt', (
    ('cue', BDVideoCUE),
    ('chd', BDVideoCHD),
    ('chd-cd', BDVideoCHDCD),
    ('iso', BDVideoISO),
))
def test_bd_video_formats(tmp_path: Path, kind: str, fmt: type[BDVideoCUE | BDVideoCHD | BDVideoCHDCD | BDVideoISO]) -> None:
    assert fmt.META.priority == 700
    assert fmt.META.fallback is False
    assert fmt in BD_VIDEO.formats

    iso = build_iso9660({
        'BDMV/index.bdmv': b'INDX0200' + bytes(32),
        'BDMV/MovieObject.bdmv': b'MOBJ0200' + bytes(32),
    })
    path = _write_bd(tmp_path, kind, iso)

    assert fmt.file_match(path) is FormatMatch.FULL_MATCH
    with open_file(path) as opened:
        assert fmt.file_match(opened) is FormatMatch.FULL_MATCH

    rom = fmt(path)
    assert rom.META.platform == 'BD-Video'
    assert rom.media is OpticalMedia.BD_SL
    assert rom.serial is None
    assert canonical_files(rom) == {'chd': {'.iso': iso}, 'chd-cd': {'.bin': iso}}.get(kind)
    assert rom['fs0'] is rom['track01']
    check_libretro_id(rom, retroarch_single_track_id(kind, path, iso))
    assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]


@pytest.mark.parametrize('files', (
    {'BDMV/index.bdmv': b'BAD!', 'BDMV/MovieObject.bdmv': b'MOBJ0200'},
    {'BDMV/index.bdmv': b'INDX0200', 'BDMV/MovieObject.bdmv': b'BAD!'},
    {'BDMV/index.bdmv': b'INDX0200'},
))
def test_bd_video_invalid(tmp_path: Path, files: dict[str, bytes]) -> None:
    path = _write_bd(tmp_path, 'iso', build_iso9660(files))
    assert BDVideoISO.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        BDVideoISO(path)


def test_toc(tmp_path: Path) -> None:
    '''RetroArch identifies BD-Video images described by TOC files, which it does not read as disc images, by the CRC32 of the TOC file.'''
    path = write_iso_toc(tmp_path, build_iso9660({
        'BDMV/index.bdmv': b'INDX0200' + bytes(32),
        'BDMV/MovieObject.bdmv': b'MOBJ0200' + bytes(32),
    }))
    assert BDVideoTOC.file_match(path) is FormatMatch.FULL_MATCH
    check_ids(BDVideoTOC(path), path.read_bytes())


def test_isz_libretro_id(tmp_path: Path) -> None:
    '''RetroArch does not decode ISZ images, and identifies them by the CRC32 of the file. The derived ID is that of the disc.'''
    check_isz_libretro_id(BDVideoISZ, tmp_path, build_iso9660({
        'BDMV/index.bdmv': b'INDX0200' + bytes(32),
        'BDMV/MovieObject.bdmv': b'MOBJ0200' + bytes(32),
    }), serial=None)


def test_bare_image_libretro_id(tmp_path: Path) -> None:
    '''RetroArch identifies ISO images only by serial number, and images with other extensions by the CRC32 of the file.'''
    check_bare_image_ids(BDVideoISO, tmp_path, build_iso9660({
        'BDMV/index.bdmv': b'INDX0200' + bytes(32),
        'BDMV/MovieObject.bdmv': b'MOBJ0200' + bytes(32),
    }))
