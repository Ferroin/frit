# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for conversion dispatch and unsupported conversions.'''

from typing import TYPE_CHECKING
lazy from dataclasses import replace
lazy from io import BytesIO

import pytest

lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.formats.nintendo.gameboy import GameBoyCGBSupported
lazy from frit.core.rom.convert import LINE_ENDING_OPTION, ConversionOption, ROMConverter, resolve_line_ending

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


def _options_converter(source_id: str, calls: list[Any], validate: Callable[..., None] | None = None) -> ROMConverter:
    return ROMConverter({source_id: lambda *args: calls.append(args)}, {
        'flag': ConversionOption(type=bool, default=False, doc='A flag.'),
        'level': ConversionOption(type=int, doc='A level.'),
        'mode': ConversionOption(type=str, default='fast', doc='A mode.', choices=('fast', 'small')),
        'codecs': ConversionOption(type=tuple, doc='Some codecs.', choices=('a', 'b')),
        'tags': ConversionOption(type=tuple, default=('x',), doc='Some tags.'),
    }, validate)


def test_check_options() -> None:
    '''Options MUST be normalized, with fixed defaults filled in and options without one left out.'''
    converter = _options_converter('sample', [])
    defaults = {'flag': False, 'mode': 'fast', 'tags': ('x',)}
    checked = converter.check_options({})
    assert isinstance(checked, frozendict)
    assert checked == defaults
    assert converter.check_options(dict.fromkeys(converter.options)) == defaults
    assert converter.check_options({'codecs': ['b', 'a'], 'tags': [], 'flag': True, 'level': 0, 'mode': 'small'}) == {
        'codecs': ('b', 'a'), 'tags': (), 'flag': True, 'level': 0, 'mode': 'small',
    }


@pytest.mark.parametrize(('options', 'error', 'message'), (
    ({'speed': 1}, ValueError, "Unknown conversion option 'speed', must be one of: flag, level, mode, codecs, tags"),
    ({'speed': None}, ValueError, 'Unknown conversion option'),
    ({'level': True}, TypeError, "'level' must be of type int, not True"),
    ({'flag': 1}, TypeError, "'flag' must be of type bool, not 1"),
    ({'mode': 5}, TypeError, "'mode' must be of type str, not 5"),
    ({'mode': 'slow'}, ValueError, "Invalid value 'slow' for conversion option 'mode', must be one of: fast, small"),
    ({'codecs': ['a', 'c']}, ValueError, "Invalid value 'c'"),
    ({'codecs': 'a'}, TypeError, "'codecs' must be a list of strings"),
    ({'codecs': b'a'}, TypeError, "'codecs' must be a list of strings"),
    ({'codecs': 5}, TypeError, "'codecs' must be a list of strings"),
    ({'tags': ['x', 5]}, TypeError, "'tags' must be a list of strings"),
    ({'tags': ['x', '']}, ValueError, "'tags' must not contain empty strings"),
))
def test_check_options_refused(options: dict[str, Any], error: type[Exception], message: str) -> None:
    '''Unknown options and values that are not allowed MUST be refused.'''
    with pytest.raises(error, match=message):
        _options_converter('sample', []).check_options(options)


def test_check_options_without_options() -> None:
    '''A converter without options MUST refuse any option.'''
    converter = ROMConverter({'sample': lambda *_: None})
    assert converter.check_options({}) == {}
    assert converter.info == {}
    with pytest.raises(ValueError, match="'level', the format has no conversion options"):
        converter.check_options({'level': 1})


def test_validate_options() -> None:
    '''The validation function MUST get the normalized options, and its errors MUST be passed on.'''
    def validate(options: Any) -> None:
        seen.append(options)
        if options.get('level', 0) > 9:
            raise ValueError('level is too high')

    seen: list[Any] = []
    converter = _options_converter('sample', [], validate)
    assert converter.check_options({'level': 9}) is seen[0]
    with pytest.raises(ValueError, match='level is too high'):
        converter.check_options({'level': 10})


def test_converter_info() -> None:
    '''Options MUST be described with the user-facing names of their types.'''
    info = _options_converter('sample', []).info
    assert info['flag'] == {'type': 'bool', 'default': False, 'description': 'A flag.'}
    assert info['level'] == {'type': 'int', 'default': None, 'description': 'A level.'}
    assert info['mode'] == {'type': 'str', 'default': 'fast', 'description': 'A mode.', 'choices': ('fast', 'small')}
    assert info['codecs'] == {'type': 'list[str]', 'default': None, 'description': 'Some codecs.', 'choices': ('a', 'b')}


@pytest.mark.romtest
def test_convert_options(source_rom: ROM, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ROM.convert() MUST prefer given options to configured ones, and those to the defaults of the format.'''
    from frit.core.rom import base

    configured = {'level': 4, 'mode': 'small'}
    lookups: list[Any] = []
    calls: list[Any] = []

    def defaults(*args: Any) -> dict[str, Any]:
        lookups.append(args)
        return configured

    monkeypatch.setattr(base, 'conversion_defaults', defaults)
    rom_format = type(source_rom)
    monkeypatch.setattr(rom_format, 'META', replace(rom_format.META, converter=_options_converter(source_rom.META.id, calls)))
    assert rom_format.META.info['conversion_options'] == _options_converter('', []).info
    target = tmp_path / 'target'

    def convert(options: dict[str, Any], **kwargs: Any) -> Any:
        assert rom_format.convert(source_rom, target, options, **kwargs) is None
        rom, path, used = calls.pop()
        assert rom is source_rom and path == target
        return used

    fixed = {'flag': False, 'tags': ('x',)}
    assert convert({}) == {**fixed, 'level': 4, 'mode': 'small'}
    assert lookups == [(rom_format, source_rom, {})]
    assert convert({'level': 5}) == {**fixed, 'level': 5, 'mode': 'small'}
    assert convert({'level': None, 'mode': None}) == {**fixed, 'mode': 'fast'}
    lookups.clear()
    assert convert({'flag': True}, use_plugin_defaults=False) == {**fixed, 'flag': True, 'mode': 'fast'}
    assert not lookups

    with pytest.raises(ValueError, match='Unknown conversion option'):
        rom_format.convert(source_rom, target, {'speed': 1})
    assert not calls


@pytest.mark.parametrize(('value', 'expected'), (('lf', '\n'), ('crlf', '\r\n'), ('native', '\r')))
def test_line_ending(monkeypatch: pytest.MonkeyPatch, value: str, expected: str) -> None:
    '''Every choice of the line ending option MUST be supported.'''
    from frit.core.rom import convert

    monkeypatch.setattr(convert.os, 'linesep', '\r')
    assert value in LINE_ENDING_OPTION.choices
    assert resolve_line_ending(value) == expected


def test_line_ending_unknown() -> None:
    '''Other line endings MUST be refused.'''
    with pytest.raises(ValueError, match='Unknown line ending'):
        resolve_line_ending('cr')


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
