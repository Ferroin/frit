# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.formats.ninteno.pokemon_mini'''

from __future__ import annotations

import json

from pathlib import Path
from typing import Final

import pytest

from pyrmtk.file import ROMFile
from pyrmtk.formats import FormatMatch
from pyrmtk.formats.nintendo.gameboy import GameBoy, GameBoyAdvance, GameBoyColor

SRC_PATH: Final = Path(__file__)
ROMS_JSON: Final = SRC_PATH.parent.parent.parent / 'testdata' / 'roms.json'

with ROMS_JSON.open('r') as f:
    ROM_DATA: Final[list[dict[str, str]]] = json.load(f)

GB_ROMS: Final = tuple([
    ROMS_JSON.parent / x['path'] for x in ROM_DATA if x['format'] == 'gb'
])


@pytest.mark.romtest
@pytest.mark.parametrize('p', GB_ROMS)
def test_GameBoy_file_match(p: Path) -> None:
    '''Test that GameBoy.file_match() identifies valid ROMs.'''
    with ROMFile(p) as f:
        assert GameBoy.file_match(f) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('p', GB_ROMS)
def test_GameBoy_instantiate(p: Path) -> None:
    '''Test that creating GameBoy ROM instances works.'''
    GameBoy(p)


GBC_ROMS: Final = tuple([
    ROMS_JSON.parent / x['path'] for x in ROM_DATA if x['format'] == 'gbc'
])


@pytest.mark.romtest
@pytest.mark.parametrize('p', GBC_ROMS)
def test_GameBoyColor_file_match(p: Path) -> None:
    '''Test that GameBoyColor.file_match() identifies valid ROMs.'''
    with ROMFile(p) as f:
        assert GameBoyColor.file_match(f) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('p', GBC_ROMS)
def test_GameBoyColor_instantiate(p: Path) -> None:
    '''Test that creating GameBoyColor ROM instances works.'''
    GameBoyColor(p)


GBA_ROMS: Final = tuple([
    ROMS_JSON.parent / x['path'] for x in ROM_DATA if x['format'] == 'gba'
])


@pytest.mark.romtest
@pytest.mark.parametrize('p', GBA_ROMS)
def test_GameBoyAdvance_file_match(p: Path) -> None:
    '''Test that GameBoyAdvance.file_match() identifies valid ROMs.'''
    with ROMFile(p) as f:
        assert GameBoyAdvance.file_match(f) is FormatMatch.FULL_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('p', GBA_ROMS)
def test_GameBoyAdvance_instantiate(p: Path) -> None:
    '''Test that creating GameBoyAdvance ROM instances works.'''
    GameBoyAdvance(p)
