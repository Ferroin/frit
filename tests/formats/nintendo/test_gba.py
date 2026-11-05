# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.formats.ninteno.gba'''

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from frit.formats.nintendo.gba import GameBoyAdvance
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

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
