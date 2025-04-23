# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.formats.ninteno.nes'''

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from pyrmtk.formats.nintendo.nes import iNES
from pyrmtk.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

iNES_ROMS: Final = (
    '240pee.nes',
)


@pytest.mark.romtest
@pytest.mark.parametrize('n', iNES_ROMS)
def test_GameBoy_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameBoy.file_match() identifies valid ROMs.'''
    assert iNES.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', iNES_ROMS)
def test_GameBoy_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameBoy ROM instances works.'''
    iNES(get_test_data(n))
