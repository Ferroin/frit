# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.formats.ninteno.gameboy'''

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

import frit.formats.nintendo.gameboy as format_module

from frit.formats.nintendo.gameboy import GameBoy, GameBoyCGBSupported, GameBoyCGBUnsupported, GameBoyColor
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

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


def test_public_format_alias() -> None:
    '''Original imports MUST resolve to the same registered format.'''
    assert format_module.GameBoy is format_module.GAME_BOY
    with pytest.raises(AttributeError, match='has no attribute'):
        getattr(format_module, 'missing_format')
