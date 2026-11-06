# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for conversion dispatch and unsupported conversions.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'frit.formats.nintendo.gameboy',
    'frit.rom.convert',
    'frozendict',
    'pytest',
    'typing',
)

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from frozendict import frozendict

from frit.formats.nintendo.gameboy import GameBoyCGBUnsupported
from frit.rom.convert import ROMConverter

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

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


@pytest.mark.parametrize('configured', (False, True))
def test_converter_metadata(configured: bool) -> None:
    '''Converters MUST expose their supported format IDs and availability.'''
    def convert(source: ROM, target: Path) -> None:
        pass

    converters = frozendict({'sample': convert}) if configured else frozendict()
    converter = ROMConverter(converters)
    assert bool(converter) is configured
    assert converter.formats == (frozenset({'sample'}) if configured else frozenset())


@pytest.mark.romtest
def test_byte_order_conversion(source_rom: ROM, tmp_path: Path) -> None:
    '''Byte-order conversion MUST transform all bytes and restore the source position.'''
    from frit.rom.convert import convert_byte_order

    source = source_rom['raw']
    source.seek(0)
    original = source.read()
    source.seek(0x3)
    target = tmp_path / 'swapped.gb'
    convert_byte_order((1, 0))(source_rom, target)
    expected = b''.join(original[index:index + 2][::-1] for index in range(0, len(original), 2))
    assert target.read_bytes() == expected
    assert source.tell() == 0x3

    with pytest.raises(FileExistsError):
        convert_byte_order((1, 0))(source_rom, target)

    assert target.read_bytes() == expected
