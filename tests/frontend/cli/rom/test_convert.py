# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the ROM conversion command.'''

from typing import TYPE_CHECKING

import pytest

lazy from click.testing import CliRunner

from frit.frontend.cli.util import ExitStatus
lazy import frit.frontend.cli.rom.convert as convert_module

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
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


@pytest.mark.parametrize('ifmt, ofmt', ((RAW, INES), (INES, 'nintendo-entertainment-system')))
def test_convert_unsupported(
    ifmt: str, ofmt: str, get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Unsupported conversions MUST exit with the invalid-format status without writing output.'''
    output = tmp_path / 'output.nes'
    messages: list[str] = []
    monkeypatch.setattr(convert_module, 'log_message', lambda log, level, msg: messages.append(msg))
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
