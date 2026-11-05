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

GG_ROMS: Final = ('synthetic-japan.gg', 'synthetic-export.gg', 'synthetic-international.gg')


@pytest.fixture
def get_test_data(get_test_data: Callable[[str], Path], tmp_path: Path) -> Callable[[str], Path]:
    '''Generate Game Gear headers using https://www.smspower.org/Development/ROMHeader.'''
    def get_rom(name: str) -> Path:
        if name not in GG_ROMS:
            return get_test_data(name)

        # Regions 5, 6, and 7 identify Japanese, export, and international Game Gear cartridges.
        region = 0x5 + GG_ROMS.index(name)
        data = bytearray(0x8000)
        data[0x7ff0:0x7ff8] = b'TMR SEGA'
        data[0x7fff] = (region << 4) | 0xc  # Size code 0xc means 32 KiB.
        path = tmp_path / name
        path.write_bytes(data)
        return path

    return get_rom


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
    rom = GameGear(get_test_data(n))
    header = rom.headers['Sega Master System / Game Gear cartridge header']
    assert header['System Type'].value == 'Game Gear'
    assert header['Region'].value == ('Japan', 'Export', 'International')[GG_ROMS.index(n)]
    assert header['ROM Size'].value == 0x8000
    assert header['Checksum'].valid is True


@pytest.mark.parametrize('region', (0x3, 0x4))
def test_GameGear_rejects_master_system_headers(region: int, tmp_path: Path) -> None:
    '''The same header structure MUST NOT make an SMS cartridge match Game Gear.'''
    data = bytearray(0x8000)
    data[0x7ff0:0x7ff8] = b'TMR SEGA'
    data[0x7fff] = (region << 4) | 0xc
    path = tmp_path / 'master-system.gg'
    path.write_bytes(data)
    assert GameGear.file_match(path) == FormatMatch.BAD_STRUCTURE
