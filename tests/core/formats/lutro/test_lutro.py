# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Lutro opens .lutro ZIP archives and loads main.lua or main.luac.

   https://github.com/libretro/libretro-lutro/blob/master/lutro.c
'''

from typing import TYPE_CHECKING
lazy from zipfile import ZipFile

import pytest

from frit.core.formats.lutro.lutro import Lutro, LutroHeader
from frit.core.types.format import FormatMatch
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('entry', ('main.lua', 'main.luac'))
def test_lutro_in_zip(entry: str, tmp_path: Path) -> None:
    inner = tmp_path / 'game.lutro'
    with ZipFile(inner, 'w') as archive:
        archive.writestr(entry, b'')
        archive.writestr('readme.txt', b'notes')
    path = tmp_path / 'package.zip'
    with ZipFile(path, 'w') as archive:
        archive.write(inner, inner.name)
    assert FORMAT_REGISTRY.detect_format(path) == [(Lutro, FormatMatch.FULL_MATCH)]
    rom = Lutro(path)
    assert rom.headers[LutroHeader.META.name]['Members'].value == [entry, 'readme.txt']
    assert rom['data'].read() == inner.read_bytes()


def test_damaged_lutro(tmp_path: Path) -> None:
    path = tmp_path / 'corrupt.lutro'
    path.write_bytes(b'PK\x03\x04' + bytes(32))
    assert Lutro.file_match(path) == FormatMatch.BAD_STRUCTURE
