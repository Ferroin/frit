# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for ROM information commands.'''

from typing import TYPE_CHECKING
lazy from types import SimpleNamespace

lazy import pytest
lazy import yaml

lazy from click.testing import CliRunner

lazy import frit.frontend.cli.rom.info as info_module

lazy from frit.core.formats.nintendo.nes import iNES
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

INES: Final = 'nintendo-entertainment-system-ines'


def test_lrid(get_test_data: Callable[[str], Path]) -> None:
    '''The lrid command MUST print the libretro CRC of the ROM.'''
    path = get_test_data('240pee.nes')
    result = CliRunner().invoke(info_module.lrid, ('--format', INES, '--no-autopatch', str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.output == f'{iNES(path, autopatch=False).hashes["libretro_crc"]}\n'


def test_rahash(get_test_data: Callable[[str], Path]) -> None:
    '''The rahash command MUST print the RetroAchievements hash of the ROM.'''
    path = get_test_data('240pee.nes')
    result = CliRunner().invoke(info_module.rahash, ('--format', INES, '--no-autopatch', str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.output == f'{iNES(path, autopatch=False).hashes["retroachievements_hash"]}\n'


def test_info(get_test_data: Callable[[str], Path]) -> None:
    '''The info command MUST print the YAML information for the ROM.'''
    path = get_test_data('240pee.nes')
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'info', '--format', INES, '--no-autopatch', str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == iNES(path, autopatch=False).serializable_info


def test_rahash_unsupported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The rahash command MUST exit with the not-supported status for formats RetroAchievements does not support.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(b'rom')
    rom = SimpleNamespace(META=SimpleNamespace(name='Test', ra_hash=SimpleNamespace(NAME='Not Supported')))
    messages: list[str] = []
    monkeypatch.setattr(info_module, 'get_rom', lambda *args: rom)
    monkeypatch.setattr(info_module, 'log_message', lambda log, level, msg: messages.append(msg))
    result = CliRunner().invoke(info_module.rahash, (str(path),))
    assert result.exit_code == ExitStatus.NOT_SUPPORTED
    assert result.output == ''
    assert messages == ['Test ROMs are not supported by RetroAchievements']
