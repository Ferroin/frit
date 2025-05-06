# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.formats.ninteno.snes'''

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from pyrmtk.formats.nintendo.snes import SNES, SNESHeadered, SNESRaw
from pyrmtk.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

SNES_SWC_ROMS: Final[tuple[str]] = tuple()  # type: ignore

SNES_RAW_ROMS: Final[tuple[str]] = (
    '240pSuite.sfc',
)

SNES_ROMS: Final = SNES_SWC_ROMS + SNES_RAW_ROMS


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_ROMS)
def test_SNES_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that SNES.file_match() identifies valid ROMs.'''
    assert SNES.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_ROMS)
def test_SNES_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating SNES ROM instances works.'''
    SNES(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_SWC_ROMS)
def test_SNESHeadered_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that SNESHeadered.file_match() identifies valid ROMs.'''
    assert SNESHeadered.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_SWC_ROMS)
def test_SNESHeadered_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating SNESHeadered ROM instances works.'''
    SNESHeadered(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_RAW_ROMS)
def test_SNESRaw_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that SNESRaw.file_match() identifies valid ROMs.'''
    assert SNESRaw.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', SNES_RAW_ROMS)
def test_SNESRaw_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating SNESRaw ROM instances works.'''
    SNESRaw(get_test_data(n))
