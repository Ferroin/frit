# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.formats.nintendo.snes'''

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from frit.formats.nintendo.snes import SNES, SNESHeadered, SNESRaw
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

SNES_SWC_ROMS: Final = ('synthetic-header.swc',)

SNES_RAW_ROMS: Final[tuple[str]] = (
    '240pSuite.sfc',
)

SNES_ROMS: Final = SNES_SWC_ROMS + SNES_RAW_ROMS


@pytest.fixture
def get_test_data(get_test_data: Callable[[str], Path], tmp_path: Path) -> Callable[[str], Path]:
    '''Wrap the bundled homebrew in a synthetic SWC header documented by Fullsnes.

       https://problemkaputt.de/fullsnes.htm#snescartcopierheaders
    '''
    def get_rom(name: str) -> Path:
        if name not in SNES_SWC_ROMS:
            return get_test_data(name)

        payload = get_test_data('240pSuite.sfc').read_bytes()
        header = bytearray(0x200)
        header[0:0x2] = (len(payload) // 0x2000).to_bytes(2, 'little')
        header[0x8:0xa] = b'\xaa\xbb'
        header[0xa] = 0x04
        path = tmp_path / name
        path.write_bytes(header + payload)
        return path

    return get_rom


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
    path = get_test_data(n)
    rom = SNESHeadered(path)
    header = rom.copier_header
    assert len(header.raw) == 0x200
    assert header.fields['File ID Code'] == b'\xaa\xbb'
    assert header['File ID Type'].value == 0x04
    assert header['Reported ROM Size'].value == len(path.read_bytes()) - 0x200
    assert header['External Cartridge Memory Image'].value is False
    assert rom['data'].size == len(path.read_bytes()) - 0x200
    assert rom['data'].read() == path.read_bytes()[0x200:]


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


@pytest.mark.romtest
@pytest.mark.parametrize('offset, replacement', ((0x8, b'XX'), (0xa, b'\0')))
def test_SNESHeadered_rejects_invalid_copier_header(
    offset: int, replacement: bytes, get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''SWC detection MUST require the documented file identifier and program type.'''
    data = bytearray(get_test_data(SNES_SWC_ROMS[0]).read_bytes())
    data[offset:offset + len(replacement)] = replacement
    path = tmp_path / 'invalid.swc'
    path.write_bytes(data)
    assert SNESHeadered.file_match(path) == FormatMatch.BAD_STRUCTURE
