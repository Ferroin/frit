# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the ROM conversion command.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'frit.cli.rom.convert',
    'frit.cli.util',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from click.testing import CliRunner

import frit.cli.rom.convert as convert_module

from frit.cli.util import ExitStatus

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
