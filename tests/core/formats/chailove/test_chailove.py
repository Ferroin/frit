# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The ChaiLove loader requires a main.chai entry point in a package.

   https://github.com/libretro/libretro-chailove/blob/master/src/love/script.cpp
   https://github.com/libretro/libretro-chailove/blob/master/src/love/filesystem.cpp
'''

from typing import TYPE_CHECKING
lazy from zipfile import ZipFile

import pytest

from frit.core.formats.chailove.chailove import ChaiLove, ChaiLoveHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def test_chailove(tmp_path: Path) -> None:
    path = tmp_path / 'game.chailove'
    with ZipFile(path, 'w') as archive:
        archive.writestr('assets/', b'')
        archive.writestr('main.chai', 'def load() {}')
        archive.writestr('assets/picture.png', b'')
    assert FORMAT_REGISTRY.detect_format(path) == [(ChaiLove, FormatMatch.FULL_MATCH)]
    rom = ChaiLove(path)
    check_ids(rom, path.read_bytes())
    assert rom.headers[ChaiLoveHeader.META.name]['Members'].value == ['main.chai', 'assets/picture.png']
    assert rom['data'].read() == path.read_bytes()


@pytest.mark.parametrize('entry', ('main.lua', 'nested/main.chai', 'main.chai/'))
def test_invalid_chailove(entry: str, tmp_path: Path) -> None:
    path = tmp_path / 'invalid.chailove'
    with ZipFile(path, 'w') as archive:
        archive.writestr(entry, b'')
    assert ChaiLove.file_match(path) == FormatMatch.BAD_STRUCTURE
