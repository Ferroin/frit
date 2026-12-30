# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for UMD Video disc image formats.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.media import UMD_VIDEO, UMDVideoCHD, UMDVideoCHDCD, UMDVideoCUE, UMDVideoISO
lazy from frit.core.file import open_file
lazy from frit.core.formats.media.umd import UMDVideoISZ, UMDVideoTOC
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.disc_descriptors import write_iso_toc
lazy from tests.helpers import canonical_files
lazy from tests.isz_images import check_isz_libretro_id
lazy from tests.upstream_ids import check_bare_image_ids, check_ids, check_libretro_id, retroarch_serial, retroarch_single_track_id

lazy from ._builder import build_cd_chd, build_dvd_chd, build_iso9660, build_sfo, write_cue

if TYPE_CHECKING:
    from pathlib import Path


def _umd_iso(*, category: bytes = b'UV\0', region: int | None = 1) -> bytes:
    entries: list[tuple[str, int, bytes]] = [
        ('CATEGORY', 0x0204, category),
        ('DISC_ID', 0x0204, b'ULUS90001\0'),
        ('TITLE', 0x0204, b'Synthetic UMD Video\0'),
    ]
    if region is not None:
        entries.append(('REGION_CODE', 0x0404, region.to_bytes(4, 'little')))
    return build_iso9660({'UMD_VIDEO/PARAM.SFO': build_sfo(entries)})


def _write_umd(tmp_path: Path, kind: str, data: bytes) -> Path:
    if kind == 'iso':
        path = tmp_path / 'umd.iso'
        path.write_bytes(data)
        return path
    if kind == 'chd':
        path = tmp_path / 'umd.chd'
        path.write_bytes(build_dvd_chd(data))
        return path
    if kind == 'chd-cd':
        path = tmp_path / 'umd.chd'
        path.write_bytes(build_cd_chd([('MODE1', 'NONE', data, None)]))
        return path
    return write_cue(tmp_path, [('MODE1/2048', data)])


@pytest.mark.parametrize('kind,fmt', (
    ('cue', UMDVideoCUE),
    ('chd', UMDVideoCHD),
    ('chd-cd', UMDVideoCHDCD),
    ('iso', UMDVideoISO),
))
def test_umd_video_formats(tmp_path: Path, kind: str, fmt: type[UMDVideoCUE | UMDVideoCHD | UMDVideoCHDCD | UMDVideoISO]) -> None:
    assert fmt.META.priority == 700
    assert fmt.META.fallback is False
    assert fmt in UMD_VIDEO.formats

    image = _umd_iso(region=2)
    path = _write_umd(tmp_path, kind, image)
    assert fmt.file_match(path) is FormatMatch.FULL_MATCH
    with open_file(path) as opened:
        assert fmt.file_match(opened) is FormatMatch.FULL_MATCH

    rom = fmt(path)
    assert rom.META.platform == 'Sony PlayStation Portable'
    assert rom.media is OpticalMedia.UMD_SL
    assert rom.serial == 'ULUS90001'
    assert rom.info['region'] == 2
    assert canonical_files(rom) == {'chd': {'.iso': image}, 'chd-cd': {'.bin': image}}.get(kind)
    assert rom['fs0'] is rom['track01']
    check_libretro_id(rom, retroarch_single_track_id(kind, path, image))
    assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]


@pytest.mark.parametrize('kind,fmt', (
    ('cue', UMDVideoCUE),
    ('chd', UMDVideoCHD),
    ('chd-cd', UMDVideoCHDCD),
    ('iso', UMDVideoISO),
))
def test_umd_video_libretro_serial(tmp_path: Path, kind: str, fmt: type[UMDVideoCUE | UMDVideoCHD | UMDVideoCHDCD | UMDVideoISO]) -> None:
    '''RetroArch reads the serial number of discs with the PSP system ID as it does for UMD game discs, not PARAM.SFO.'''
    data = bytearray(build_iso9660({
        'UMD_DATA.BIN': b'UCUS-98612|0001|G',
        'UMD_VIDEO/PARAM.SFO': build_sfo([('CATEGORY', 0x0204, b'UV\0'), ('DISC_ID', 0x0204, b'ULUS90001\0')]),
    }))
    data[0x8008:0x8010] = b'PSP GAME'
    # The data track is stored with 2048-byte sectors in each of these images.
    serial = retroarch_serial(bytes(data), '')
    assert serial == 'UCUS-98612'
    check_libretro_id(fmt(_write_umd(tmp_path, kind, bytes(data))), f'{serial}|serial')


def test_umd_video_iso_without_serial(tmp_path: Path) -> None:
    '''RetroArch records no ID for ISO images it finds no serial number in.'''
    data = _umd_iso()
    assert retroarch_serial(data, 'umd.iso') is None
    check_libretro_id(UMDVideoISO(_write_umd(tmp_path, 'iso', data)), None)


def test_umd_video_without_region(tmp_path: Path) -> None:
    path = _write_umd(tmp_path, 'iso', _umd_iso(region=None))
    rom = UMDVideoISO(path)
    assert 'region' not in rom.info


def test_umd_video_rejects_game_category(tmp_path: Path) -> None:
    path = _write_umd(tmp_path, 'iso', _umd_iso(category=b'UG\0'))
    assert UMDVideoISO.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        UMDVideoISO(path)


def test_umd_video_rejects_oversized_sfo(tmp_path: Path) -> None:
    iso = build_iso9660({'UMD_VIDEO/PARAM.SFO': bytes(0x10_0001)})
    path = _write_umd(tmp_path, 'iso', iso)
    assert UMDVideoISO.file_match(path) is FormatMatch.BAD_STRUCTURE

    missing = _write_umd(tmp_path, 'iso', build_iso9660({'OTHER/FILE.BIN': b'x'}))
    assert UMDVideoISO.file_match(missing) is FormatMatch.BAD_STRUCTURE


def test_toc(tmp_path: Path) -> None:
    '''RetroArch identifies UMD Video images described by TOC files, which it does not read as disc images, by the CRC32 of the TOC file.'''
    path = write_iso_toc(tmp_path, _umd_iso())
    assert UMDVideoTOC.file_match(path) is FormatMatch.FULL_MATCH
    check_ids(UMDVideoTOC(path), path.read_bytes())


def test_isz_libretro_id(tmp_path: Path) -> None:
    '''RetroArch does not decode ISZ images, and identifies them by the CRC32 of the file. The derived ID is that of the disc.'''
    check_isz_libretro_id(UMDVideoISZ, tmp_path, _umd_iso(), serial=retroarch_serial(_umd_iso(), 'libretro.isz'))


def test_bare_image_libretro_id(tmp_path: Path) -> None:
    '''RetroArch identifies ISO images only by serial number, and images with other extensions by the CRC32 of the file.'''
    check_bare_image_ids(UMDVideoISO, tmp_path, _umd_iso())
