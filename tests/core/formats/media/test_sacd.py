# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Super Audio CD (SACD) disc image formats.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.media import SACD, SACDCHD, SACDCHDCD, SACDCUE, SACDISO
lazy from frit.core.file import open_file
lazy from frit.core.formats.media.sacd import SACDISZ, SACDTOC
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.disc_descriptors import write_iso_toc
lazy from tests.helpers import canonical_files
lazy from tests.isz_images import check_isz_libretro_id
lazy from tests.upstream_ids import check_bare_image_ids, check_ids, check_libretro_id, retroarch_single_track_id

lazy from ._builder import SECTOR_SIZE, build_cd_chd, build_dvd_chd, write_cue

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_SACD_TOC_OFFSET: Final = 0xff000


def _sacd_image(*, valid: bool = True) -> bytes:
    data = bytearray(512 * SECTOR_SIZE)
    if valid:
        data[_SACD_TOC_OFFSET:_SACD_TOC_OFFSET + 8] = b'SACD_TOC'
    return bytes(data)


def _write_sacd(tmp_path: Path, kind: str, data: bytes) -> Path:
    if kind == 'iso':
        path = tmp_path / 'sacd.iso'
        path.write_bytes(data)
        return path
    if kind == 'chd':
        path = tmp_path / 'sacd.chd'
        path.write_bytes(build_dvd_chd(data))
        return path
    if kind == 'chd-cd':
        path = tmp_path / 'sacd.chd'
        path.write_bytes(build_cd_chd([('MODE1', 'NONE', data, None)]))
        return path
    return write_cue(tmp_path, [('MODE1/2048', data)])


@pytest.mark.parametrize('kind,fmt', (
    ('cue', SACDCUE),
    ('chd', SACDCHD),
    ('chd-cd', SACDCHDCD),
    ('iso', SACDISO),
))
def test_sacd_formats(tmp_path: Path, kind: str, fmt: type[SACDCUE | SACDCHD | SACDCHDCD | SACDISO]) -> None:
    assert fmt.META.priority == 700
    assert fmt.META.fallback is False
    assert fmt in SACD.formats
    assert OpticalMedia.SACD_HYBRID in fmt.META.media

    image = _sacd_image()
    path = _write_sacd(tmp_path, kind, image)
    assert fmt.file_match(path) is FormatMatch.FULL_MATCH
    with open_file(path) as opened:
        assert fmt.file_match(opened) is FormatMatch.FULL_MATCH

    rom = fmt(path)
    assert rom.META.platform == 'Super Audio CD'
    assert rom.media is OpticalMedia.DVD_5
    assert rom.serial is None
    assert rom.disc_regions['whole_disc'] == (rom['track01'],)
    assert canonical_files(rom) == {'chd': {'.iso': image}, 'chd-cd': {'.bin': image}}.get(kind)
    check_libretro_id(rom, retroarch_single_track_id(kind, path, image))

    detected = FORMAT_REGISTRY.detect_format(path)
    assert detected == [(fmt, FormatMatch.FULL_MATCH)]


@pytest.mark.parametrize('kind,fmt', (
    ('cue', SACDCUE),
    ('chd', SACDCHD),
    ('chd-cd', SACDCHDCD),
    ('iso', SACDISO),
))
def test_sacd_invalid(tmp_path: Path, kind: str, fmt: type[SACDCUE | SACDCHD | SACDCHDCD | SACDISO]) -> None:
    path = _write_sacd(tmp_path, kind, _sacd_image(valid=False))
    assert fmt.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        fmt(path)


def test_toc(tmp_path: Path) -> None:
    '''RetroArch identifies Super Audio CD images described by TOC files, which it does not read as disc images, by the CRC32 of the TOC file.'''
    path = write_iso_toc(tmp_path, _sacd_image())
    assert SACDTOC.file_match(path) is FormatMatch.FULL_MATCH
    check_ids(SACDTOC(path), path.read_bytes())


def test_isz_libretro_id(tmp_path: Path) -> None:
    '''RetroArch does not decode ISZ images, and identifies them by the CRC32 of the file. The derived ID is that of the disc.'''
    check_isz_libretro_id(SACDISZ, tmp_path, _sacd_image(), serial=None)


def test_bare_image_libretro_id(tmp_path: Path) -> None:
    '''RetroArch identifies ISO images only by serial number, and images with other extensions by the CRC32 of the file.'''
    check_bare_image_ids(SACDISO, tmp_path, _sacd_image())
