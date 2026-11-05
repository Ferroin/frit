# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.formats.sega.md'''

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from frit.formats.sega.md import MegaDrive, Pico, Sega32X
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

MD_ROMS: Final = (
    '240pSuite_emu.md',
)

S32X_ROMS: Final[tuple[str, ...]] = tuple()
PICO_ROMS: Final[tuple[str, ...]] = tuple()


@pytest.mark.romtest
@pytest.mark.parametrize('n', MD_ROMS)
def test_MegaDrive_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that MegaDrive.file_match() identifies valid ROMs.'''
    assert MegaDrive.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', MD_ROMS)
def test_MegaDrive_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating MegaDrive ROM instances works.'''
    MegaDrive(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', S32X_ROMS)
def test_Sega32X_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that Sega32X.file_match() identifies valid ROMs.'''
    assert Sega32X.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', S32X_ROMS)
def test_Sega32X_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating Sega32X ROM instances works.'''
    Sega32X(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', PICO_ROMS)
def test_Pico_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that Pico.file_match() identifies valid ROMs.'''
    assert Pico.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', PICO_ROMS)
def test_Pico_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating Pico ROM instances works.'''
    Pico(get_test_data(n))
