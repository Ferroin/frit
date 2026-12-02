# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for conversion dispatch and unsupported conversions.'''

from typing import TYPE_CHECKING
lazy from dataclasses import replace
lazy from io import BytesIO

import pytest

lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.formats.nintendo.gameboy import GameBoyCGBSupported
lazy from frit.core.rom.convert import ROMConverter

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any

    from frit.core.rom.base import ROM


@pytest.fixture
def source_rom(get_test_data: Callable[[str], Path]) -> ROM:
    '''Use the existing redistributable Game Boy homebrew fixture.'''
    return GameBoyCGBSupported(get_test_data('gb240p.gb'))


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
    from frit.core.rom.convert import convert_byte_order

    source = source_rom['patched']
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


@pytest.mark.romtest
def test_byte_order_conversion_patched(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Byte-order conversion MUST convert the softpatched ROM without touching the unpatched data.'''
    from frit.core.rom.convert import convert_byte_order

    path = get_test_data('gb240p.gb')
    original = path.read_bytes()
    modified = original[:0x200] + bytes((original[0x200] ^ 0xff, original[0x201] ^ 0xff)) + original[0x202:]
    patch = tmp_path / 'gb240p.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(modified)))
    rom = GameBoyCGBSupported(path, patches=(patch,), autopatch=False)
    raw = rom['raw']
    raw.seek(0x5)
    target = tmp_path / 'swapped.gb'
    convert_byte_order((1, 0))(rom, target)
    assert target.read_bytes() == b''.join(modified[index:index + 2][::-1] for index in range(0, len(modified), 2))
    assert raw.tell() == 0x5
    raw.seek(0)
    assert raw.read() == original


def test_byte_order_conversion_staged(source_rom: ROM, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Byte-order conversion output MUST NOT be visible while written, and a failed conversion MUST leave nothing.'''
    from frit.core.rom import convert as convert_module

    target = tmp_path / 'swapped.gb'
    real = convert_module.copy_file_data
    seen: list[bool] = []

    def copy(*args: Any, **kwargs: Any) -> Any:
        seen.append(target.exists())
        if fail:
            raise OSError('write failed')
        return real(*args, **kwargs)

    monkeypatch.setattr(convert_module, 'copy_file_data', copy)
    fail = True
    with pytest.raises(OSError, match='write failed'):
        convert_module.convert_byte_order((1, 0))(source_rom, target)
    assert not list(tmp_path.iterdir())

    fail = False
    convert_module.convert_byte_order((1, 0))(source_rom, target)
    assert seen == [False, False]
    assert target.exists()
