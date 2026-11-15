# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for BD-Video disc image formats.'''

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
)

from typing import TYPE_CHECKING

import pytest

from frit.core.file import open_file
from frit.core.formats.media import BD_VIDEO, BDVideoCHD, BDVideoCHDCD, BDVideoCUE, BDVideoISO
from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom.optical import OpticalMedia
from frit.core.types.format import FormatMatch, InvalidFormat

from ._builder import build_cd_chd, build_dvd_chd, build_iso9660, write_cue

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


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
    assert fmt.META.priority == 500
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
    assert rom['fs0'] is rom['track01']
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
