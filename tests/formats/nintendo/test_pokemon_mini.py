# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.formats.nintendo.pokemon_mini'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.formats.nintendo.pokemon_mini',
    'frit.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.formats.nintendo.pokemon_mini import PokemonMini
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

ROMS: Final = (
    '6shades.min',
    'popscrol.min',
)


@pytest.mark.romtest
@pytest.mark.parametrize('n', ROMS)
def test_PokemonMini_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that PokemonMini.file_match() identifies valid ROMs.'''
    assert PokemonMini.file_match(get_test_data(n)) is FormatMatch.FULL_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', ROMS)
def test_PokemonMini_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating PokemonMini ROM instances works.'''
    PokemonMini(get_test_data(n))
