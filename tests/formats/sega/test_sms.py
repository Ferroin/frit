# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.formats.sega.sms'''

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from frit.formats.sega.sms import GameGear, MasterSystem
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

SMS_ROMS: Final = (
    '240p.sms',
)

GG_ROMS: Final[tuple[str, ...]] = tuple()


@pytest.mark.romtest
@pytest.mark.parametrize('n', SMS_ROMS)
def test_MasterSystem_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that MasterSystem.file_match() identifies valid ROMs.'''
    assert MasterSystem.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', SMS_ROMS)
def test_MasterSystem_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating MasterSystem ROM instances works.'''
    MasterSystem(get_test_data(n))


@pytest.mark.romtest
@pytest.mark.parametrize('n', GG_ROMS)
def test_GameGear_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that GameGear.file_match() identifies valid ROMs.'''
    assert GameGear.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', GG_ROMS)
def test_GameGear_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating GameGear ROM instances works.'''
    GameGear(get_test_data(n))
