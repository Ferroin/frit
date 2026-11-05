# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.formats.sega.md'''

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

import frit.formats.sega.md as format_module

from frit.formats.sega.md import MegaDrive, Pico, Sega32X
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

MD_ROMS: Final = (
    '240pSuite_emu.md',
)

S32X_ROMS: Final = ('synthetic.32x',)
PICO_ROMS: Final = ('synthetic-pico.md',)


@pytest.fixture
def get_test_data(get_test_data: Callable[[str], Path], tmp_path: Path) -> Callable[[str], Path]:
    '''Generate zero-filled cartridges using https://plutiedev.com/rom-header.'''
    def get_rom(name: str) -> Path:
        if name not in S32X_ROMS + PICO_ROMS:
            return get_test_data(name)

        data = bytearray(0x400)
        data[0x100:0x200] = b' ' * 0x100
        system = b'SEGA 32X' if name in S32X_ROMS else b'SEGA PICO'
        data[0x100:0x110] = system.ljust(16, b' ')
        data[0x110:0x120] = b'(C)TEST 2026.NOV'
        data[0x120:0x150] = b'SYNTHETIC CARTRIDGE'.ljust(48, b' ')
        data[0x150:0x180] = b'SYNTHETIC CARTRIDGE'.ljust(48, b' ')
        data[0x180:0x18e] = b'GM 00000000-00'
        data[0x18e:0x190] = b'\0\0'  # The checksum covers the zero-filled payload at 0x200 onwards.
        data[0x190:0x1a0] = b'J'.ljust(16, b' ')
        data[0x1a0:0x1a4] = b'\0' * 4
        data[0x1a4:0x1a8] = (len(data) - 1).to_bytes(4, 'big')
        data[0x1a8:0x1ac] = bytes.fromhex('00ff0000')
        data[0x1ac:0x1b0] = bytes.fromhex('00ffffff')
        data[0x1f0:0x1f3] = b'JUE'
        path = tmp_path / name
        path.write_bytes(data)
        return path

    return get_rom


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
    rom = Sega32X(get_test_data(n))
    header = rom.headers['Sega Mega Drive / Genesis / 32X cartridge header']
    assert header['System Type'].value == 'Sega 32X'
    assert header['ROM End Address'].value == 0x3ff
    assert header['ROM Checksum'].valid is True


@pytest.mark.romtest
@pytest.mark.parametrize('n', PICO_ROMS)
def test_Pico_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that Pico.file_match() identifies valid ROMs.'''
    assert Pico.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', PICO_ROMS)
def test_Pico_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating Pico ROM instances works.'''
    rom = Pico(get_test_data(n))
    header = rom.headers['Sega Mega Drive / Genesis / 32X cartridge header']
    assert header['System Type'].value == 'Sega Pico'
    assert header['ROM End Address'].value == 0x3ff
    assert header['ROM Checksum'].valid is True


def test_public_format_alias() -> None:
    '''Original imports MUST resolve to the same registered format.'''
    assert format_module.TeraDrive is format_module.TERA_DRIVE
    with pytest.raises(AttributeError, match='has no attribute'):
        getattr(format_module, 'missing_format')


@pytest.mark.parametrize('name, expected', (('synthetic.32x', Sega32X), ('synthetic-pico.md', Pico)))
def test_system_type_discrimination(name: str, expected: type[Sega32X] | type[Pico], get_test_data: Callable[[str], Path]) -> None:
    '''Each cartridge class MUST reject headers naming a different system.'''
    path = get_test_data(name)
    for candidate in (MegaDrive, Sega32X, Pico):
        match = candidate.file_match(path)
        assert match == (FormatMatch.FULL_MATCH if candidate is expected else FormatMatch.BAD_STRUCTURE)
