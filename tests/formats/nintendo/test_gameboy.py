# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.formats.ninteno.pokemon_mini'''

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from pyrmtk.formats.nintendo.gameboy import GameBoy, GameBoyAdvance, GameBoyCGBSupported, GameBoyCGBUnsupported, GameBoyColor
from pyrmtk.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

CGB_UNSUPPORTED_ROMS: Final = (
    'clk.gb',
)

CGB_SUPPORTED_ROMS: Final = (
    'gb240p.gb',
)

GB_ROMS: Final = tuple(CGB_UNSUPPORTED_ROMS + CGB_SUPPORTED_ROMS)


@pytest.mark.romtest
@pytest.mark.parametrize('n', GB_ROMS)
def test_GameBoy_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoy.file_match() identifies valid ROMs.'''
    assert GameBoy.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', GB_ROMS)
def test_GameBoy_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoy ROM instances works.'''
    GameBoy(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', CGB_SUPPORTED_ROMS)
def test_GameBoyCGBSupported_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoyCGBSupported.file_match() identifies valid ROMs.'''
    assert GameBoyCGBSupported.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', CGB_SUPPORTED_ROMS)
def test_GameBoyCGBSupported_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoyCGBSupported ROM instances works.'''
    GameBoyCGBSupported(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', CGB_UNSUPPORTED_ROMS)
def test_GameBoyCGBUnsupported_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoyCGBUnsupported.file_match() identifies valid ROMs.'''
    assert GameBoyCGBUnsupported.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', CGB_UNSUPPORTED_ROMS)
def test_GameBoyCGBUnsupported_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoyCGBUnsupported ROM instances works.'''
    GameBoyCGBUnsupported(get_test_data(n))


GBC_ROMS: Final = (
    'colors.gbc',
    'gb240p.gb',
)


@pytest.mark.romtest
@pytest.mark.parametrize('n', GBC_ROMS)
def test_GameBoyColor_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoyColor.file_match() identifies valid ROMs.'''
    assert GameBoyColor.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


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
    assert GameBoyAdvance.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', GBA_ROMS)
def test_GameBoyAdvance_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoyAdvance ROM instances works.'''
    GameBoyAdvance(get_test_data(n))
