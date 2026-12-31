# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the ROM conversion command.'''

from typing import TYPE_CHECKING
lazy from pathlib import Path
lazy from zipfile import ZipFile, is_zipfile

import pytest

lazy from click.testing import CliRunner

from frit.frontend.cli.util import ExitStatus
lazy import frit.frontend.cli.rom.convert as convert_module

lazy from tests.helpers import synthetic_n64_rom
lazy from tests.trim_roms import TRIM_ROMS

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

INES: Final = 'nintendo-entertainment-system-ines'
RAW: Final = 'nintendo-entertainment-system-raw'


def test_convert(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Conversion MUST write the ROM in the requested output format.'''
    source = get_test_data('240pee.nes')
    output = tmp_path / 'output.nes'
    result = CliRunner().invoke(convert_module.convert, ('--input-format', INES, '--no-autopatch', str(source), RAW, str(output)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert output.read_bytes() == source.read_bytes()[0x10:]


def test_convert_rom_weaver(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''The full dump of a ROM with the footer of Rom Weaver MUST be written without naming its format.'''
    source = get_test_data('trim/rom-weaver-footer-gba-ff.gba')
    output = tmp_path / 'full.gba'
    result = CliRunner().invoke(convert_module.convert, ('--no-autopatch', str(source), 'gba', str(output)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert output.read_bytes() == TRIM_ROMS['gba-ff.gba'].full()


def test_convert_to_rom_weaver(get_test_data: Callable[[str], Path], tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''A full dump MUST be trimmed, while a ROM that has no padding MUST be reported as an error.'''
    expected = get_test_data('trim/rom-weaver-footer-gba-ff.gba').read_bytes()
    source = tmp_path / 'full.gba'
    output = tmp_path / 'trimmed.gba'

    source.write_bytes(TRIM_ROMS['gba-ff.gba'].full())
    result = CliRunner().invoke(convert_module.convert, ('--no-autopatch', str(source), 'gba-rwt', str(output)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert output.read_bytes() == expected

    unpadded = tmp_path / 'unpadded.gba'
    unpadded.write_bytes(expected[:-12])
    result = CliRunner().invoke(convert_module.convert, ('--no-autopatch', str(unpadded), 'gba-rwt', str(tmp_path / 'other.gba')))
    assert result.exit_code == ExitStatus.BAD_ROM, result.output
    assert 'has no padding' in caplog.text
    assert not (tmp_path / 'other.gba').exists()


@pytest.mark.parametrize('extension', ('.z64', '.n64'))
def test_convert_to_directory(extension: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The result MUST be named after the input with the extension in use for the format, and MUST NOT replace a file.'''
    fmt = convert_module.FORMAT_REGISTRY['nintendo-64-native']
    monkeypatch.setattr(convert_module.FORMAT_REGISTRY._find(fmt), 'preferred_extension', extension)
    source = tmp_path / 'Game (v1.0).v64'
    source.write_bytes(synthetic_n64_rom(swapped=True))
    target = tmp_path / 'out'
    target.mkdir()
    arguments = ('--no-autopatch', str(source), 'nintendo-64-native', str(target))
    result = CliRunner().invoke(convert_module.convert, arguments)
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    output = target / f'Game (v1.0){extension}'
    assert list(target.iterdir()) == [output]
    assert output.read_bytes() == synthetic_n64_rom()

    output.write_bytes(b'old')
    result = CliRunner().invoke(convert_module.convert, arguments)
    assert result.exit_code == ExitStatus.FAILED_TO_OPEN_FILE, result.output
    assert output.read_bytes() == b'old'


@pytest.mark.parametrize('selected', (False, True))
@pytest.mark.parametrize(('member', 'expected'), (('a\\..\\b.v64', 'a_.._b.z64'), ('x?y.v64', 'x_y.z64'), ('CON.v64', 'CON_.z64')))
def test_convert_unsafe_member(selected: bool, member: str, expected: str, tmp_path: Path) -> None:
    '''Names from archives MUST be made safe before they are used in the directory, whether or not the member is given.'''
    source = tmp_path / 'game.zip'
    with ZipFile(source, 'w') as archive:
        archive.writestr(member, synthetic_n64_rom(swapped=True))
    # Paths of members are parsed as those of the platform, so backslashes in them already separate folders on Windows.
    if Path(member).name != member:
        if selected:
            pytest.skip('This name cannot be given on this platform')
        expected = 'b.z64'
    target = tmp_path / 'a' / 'b'
    target.mkdir(parents=True)
    path = f'{source}/{member}' if selected else str(source)
    result = CliRunner().invoke(convert_module.convert, ('--no-autopatch', path, 'nintendo-64-native', str(target)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert tuple(tmp_path.rglob('*.z64')) == (target / expected,)


def test_convert_without_extension(tmp_path: Path) -> None:
    '''A path without an extension that is not a directory MUST be used as it is.'''
    source = tmp_path / 'game.v64'
    source.write_bytes(synthetic_n64_rom(swapped=True))
    result = CliRunner().invoke(convert_module.convert, ('--no-autopatch', str(source), 'nintendo-64-native', str(tmp_path / 'out')))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert sorted(path.name for path in tmp_path.iterdir()) == ['game.v64', 'out']


@pytest.mark.parametrize('ifmt, ofmt', ((RAW, INES), (INES, 'nintendo-entertainment-system')))
def test_convert_unsupported(
    ifmt: str, ofmt: str, get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Unsupported conversions MUST exit with the invalid-format status without writing output.'''
    output = tmp_path / 'output.nes'
    messages: list[str] = []
    monkeypatch.setattr(convert_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
    result = CliRunner().invoke(
        convert_module.convert, ('--input-format', ifmt, '--no-autopatch', str(get_test_data('240pee.nes')), ofmt, str(output)),
    )
    assert result.exit_code == ExitStatus.INVALID_FORMAT, result.output
    assert messages == [f'Conversion from {ifmt} to {ofmt} is not supported']
    assert not output.exists()


def test_convert_arcade_directory(tmp_path: Path) -> None:
    source = tmp_path / 'set'
    source.mkdir()
    for name, data in (('homebrew-p1.p1', b'P'), ('100-m1.m1', b'M'), ('100-c1.c1', b'13'), ('100-c2.c2', b'24'), ('sm1.sm1', b'BIOS')):
        (source / name).write_bytes(data)
    output = tmp_path / 'set.neo'
    runner = CliRunner()
    result = runner.invoke(convert_module.convert, (str(source), 'neosd', str(output)))
    assert result.exit_code == ExitStatus.SUCCESS, result.exception
    assert output.read_bytes()[4096:] == b'PM1234'

    target = tmp_path / 'out'
    target.mkdir()
    for path, fmt in ((source, 'neosd'), (output, 'arcade')):
        result = runner.invoke(convert_module.convert, (str(path), fmt, str(target)))
        assert result.exit_code == ExitStatus.SUCCESS, result.exception
    assert sorted(path.name for path in target.iterdir()) == ['set.neo', 'set.zip']
    assert is_zipfile(target / 'set.zip')

    (source / '100-c2.c2').unlink()
    result = runner.invoke(convert_module.convert, (str(source), 'neosd', str(tmp_path / 'bad.neo')))
    assert result.exit_code == ExitStatus.BAD_ROM


@pytest.mark.parametrize(('error', 'status'), (
    (ValueError('conversion failed'), ExitStatus.BAD_ROM),
    (OSError('conversion failed'), ExitStatus.FAILED_TO_OPEN_FILE),
))
def test_conversion_reports_expected_errors(
    error: Exception, status: ExitStatus, get_test_data: Callable[[str], Path],
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    def fail(*args: object) -> None:
        raise error

    monkeypatch.setattr(convert_module.FORMAT_REGISTRY[RAW], 'convert', fail)
    source = get_test_data('240pee.nes')
    output = tmp_path / 'output.nes'
    result = CliRunner().invoke(convert_module.convert, ('--input-format', INES, '--no-autopatch', str(source), RAW, str(output)))
    assert result.exit_code == status, result.output
    assert 'conversion failed' in caplog.text
    assert not output.exists()
