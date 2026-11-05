# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.formats.nintendo.nes'''

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from frit.formats.nintendo.nes import NES, NES2, iNES
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

INES_ROMS: Final = (
    '240pee.nes',
)

NES2_ROMS: Final = ('synthetic-nes2-16k.nes', 'synthetic-nes2-32k.nes')

NES_ROMS: Final = INES_ROMS + NES2_ROMS


@pytest.fixture
def get_test_data(get_test_data: Callable[[str], Path], tmp_path: Path) -> Callable[[str], Path]:
    '''Generate NES 2.0 headers from https://www.nesdev.org/wiki/NES_2.0.'''
    def get_rom(name: str) -> Path:
        if name not in NES2_ROMS:
            return get_test_data(name)

        # NESdev specifies 16 KiB PRG units, 8 KiB CHR units, and identifier bits 0x08 at byte 7.
        prg_banks = NES2_ROMS.index(name) + 1
        header = b'NES\x1a' + bytes((prg_banks, 1, 0, 0x08)) + b'\0' * 8
        path = tmp_path / name
        path.write_bytes(header + b'\0' * (prg_banks * 0x4000 + 0x2000))
        return path

    return get_rom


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
@pytest.mark.parametrize('n', INES_ROMS)
def test_iNES_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that iNES.file_match() identifies valid ROMs.'''
    assert iNES.file_match(get_test_data(n)) > FormatMatch.EXTENSION_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', INES_ROMS)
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
    rom = NES2(get_test_data(n))
    assert rom.copier_header['NES 2.0'].value is True
    assert rom.copier_header['PRG ROM Size'].value == (NES2_ROMS.index(n) + 1) * 0x4000
    assert rom.copier_header['CHR ROM Size'].value == 0x2000
    assert rom['data'].size == (NES2_ROMS.index(n) + 1) * 0x4000 + 0x2000


@pytest.mark.parametrize('identifier', (0x00, 0x04, 0x0c))
def test_NES2_rejects_other_header_identifiers(identifier: int, tmp_path: Path) -> None:
    '''NES 2.0 MUST reject other values of byte 7 bits 2 and 3.'''
    path = tmp_path / 'other.nes'
    header = b'NES\x1a' + bytes((1, 1, 0, identifier)) + b'\0' * 8
    path.write_bytes(header + b'\0' * 0x6000)
    assert NES2.file_match(path) == FormatMatch.BAD_STRUCTURE
