# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.formats.ninteno.pokemon_mini'''

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from pyrmtk.file import ROMFile
from pyrmtk.formats import FormatMatch
from pyrmtk.formats.nintendo.pokemon_mini import PokemonMini

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

ROMS: Final = (
    '6shades.min',
    'popscrol.min',
)


@pytest.mark.romtest
@pytest.mark.parametrize('n', ROMS)
def test_PokemonMini_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that PokemonMini.file_match() identifies valid ROMs.'''
    with ROMFile(get_test_data(n)) as f:
        assert PokemonMini.file_match(f) is FormatMatch.FULL_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', ROMS)
def test_PokemonMini_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating PokemonMini ROM instances works.'''
    PokemonMini(get_test_data(n))
