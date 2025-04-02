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
from pyrmtk.formats.nintendo.pokemon_mini import PokemonMini

SRC_PATH: Final = Path(__file__)
ROMS_JSON: Final = SRC_PATH.parent.parent.parent / 'testdata' / 'roms.json'

with ROMS_JSON.open('r') as f:
    ROM_DATA: Final[list[dict[str, str]]] = json.load(f)

ROMS: Final = tuple([
    ROMS_JSON.parent / x['path'] for x in ROM_DATA if x['format'] == 'pkmn-mini'
])


@pytest.mark.romtest
@pytest.mark.parametrize('p', ROMS)
def test_PokemonMini_file_match(p: Path) -> None:
    '''Test that PokemonMini.file_match() identifies valid ROMs.'''
    with ROMFile(p) as f:
        assert PokemonMini.file_match(f) is FormatMatch.FULL_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('p', ROMS)
def test_PokemonMini_instantiate(p: Path) -> None:
    '''Test that creating PokemonMini ROM instances works.'''
    PokemonMini(p)
