# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.formats.ninteno.nes'''

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from frit.formats.nintendo.nes import NES, NES2, iNES
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

iNES_ROMS: Final = (
    '240pee.nes',
)

NES2_ROMS: Final[tuple[str, ...]] = ()

NES_ROMS: Final = iNES_ROMS + NES2_ROMS


@pytest.mark.romtest
@pytest.mark.parametrize('n', NES_ROMS)
def test_NES_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that NES.file_match() identifies valid ROMs.'''
    assert NES.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', NES_ROMS)
def test_NES_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating NES ROM instances works.'''
    NES(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', iNES_ROMS)
def test_iNES_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that iNES.file_match() identifies valid ROMs.'''
    assert iNES.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', iNES_ROMS)
def test_iNES_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating iNES ROM instances works.'''
    iNES(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', NES2_ROMS)
def test_NES2_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that NES2.file_match() identifies valid ROMs.'''
    assert NES2.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', NES2_ROMS)
def test_NES2_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating NES2 ROM instances works.'''
    NES2(get_test_data(n))
