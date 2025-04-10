# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.formats.ninteno.pokemon_mini'''

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from pyrmtk.file import ROMFile
from pyrmtk.formats import FormatMatch
from pyrmtk.formats.nintendo.gameboy import GameBoy, GameBoyAdvance, GameBoyColor

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

GB_ROMS: Final = (
    'clk.gb',
    'gb240p.gb',
)


@pytest.mark.romtest
@pytest.mark.parametrize('n', GB_ROMS)
def test_GameBoy_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoy.file_match() identifies valid ROMs.'''
    with ROMFile(get_test_data(n)) as f:
        assert GameBoy.file_match(f) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', GB_ROMS)
def test_GameBoy_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoy ROM instances works.'''
    GameBoy(get_test_data(n))


GBC_ROMS: Final = (
    'colors.gbc',
    'gb240p.gb',
)


@pytest.mark.romtest
@pytest.mark.parametrize('n', GBC_ROMS)
def test_GameBoyColor_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoyColor.file_match() identifies valid ROMs.'''
    with ROMFile(get_test_data(n)) as f:
        assert GameBoyColor.file_match(f) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', GBC_ROMS)
def test_GameBoyColor_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoyColor ROM instances works.'''
    GameBoyColor(get_test_data(n))


GBA_ROMS: Final = (
    '240pee_mb.gba',
    'gba-dvd.gba',
)


@pytest.mark.romtest
@pytest.mark.parametrize('n', GBA_ROMS)
def test_GameBoyAdvance_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoyAdvance.file_match() identifies valid ROMs.'''
    with ROMFile(get_test_data(n)) as f:
        assert GameBoyAdvance.file_match(f) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', GBA_ROMS)
def test_GameBoyAdvance_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoyAdvance ROM instances works.'''
    GameBoyAdvance(get_test_data(n))
