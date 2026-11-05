# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for conversion dispatch and unsupported conversions.'''

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from frozendict import frozendict

from frit.formats.nintendo.gameboy import GameBoyCGBUnsupported
from frit.rom.convert import ROMConverter

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.rom.base import ROM


@pytest.fixture
def source_rom(get_test_data: Callable[[str], Path]) -> ROM:
    '''Use the existing redistributable Game Boy homebrew fixture.'''
    return GameBoyCGBUnsupported(get_test_data('clk.gb'))


@pytest.mark.romtest
def test_unsupported_converter(source_rom: ROM, tmp_path: Path) -> None:
    '''An unsupported source MUST return the NotImplemented singleton.'''
    assert ROMConverter()(source_rom, tmp_path / 'target') is NotImplemented


@pytest.mark.romtest
def test_conversion_dispatch(source_rom: ROM, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A configured converter MUST receive the original ROM and target path.'''
    def convert(source: ROM, target: Path) -> None:
        assert source is source_rom
        target.write_bytes(b'converted')

    converter = ROMConverter(frozendict({source_rom.META.id: convert}))
    rom_format = type(source_rom)
    monkeypatch.setattr(rom_format, 'META', replace(rom_format.META, converter=converter))
    target = tmp_path / 'target'

    assert rom_format.convert(source_rom, target) is None
    assert target.read_bytes() == b'converted'


@pytest.mark.romtest
def test_missing_converter(source_rom: ROM, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Metadata without a converter MUST report an unsupported conversion.'''
    rom_format = type(source_rom)
    monkeypatch.setattr(rom_format, 'META', replace(rom_format.META, converter=None))

    assert rom_format.convert(source_rom, tmp_path / 'target') is NotImplemented
