# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for ROM information commands.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'frit.cli.rom.info',
    'frit.cli.util',
    'frit.core.formats.nintendo.nes',
    'pytest',
    'types',
    'typing',
    'yaml',
)

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
import yaml

from click.testing import CliRunner

import frit.cli.rom.info as info_module

from frit.cli.util import ExitStatus
from frit.core.formats.nintendo.nes import iNES

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

INES: Final = 'nintendo-entertainment-system-ines'


@pytest.mark.parametrize('command, key', (
    ('crc', 'crc32'),
    ('md5', 'md5'),
    ('sha1', 'sha1'),
    ('sha256', 'sha256'),
    ('rahash', 'retroachievements_hash'),
    ('lrid', 'libretro_crc'),
))
def test_hash_commands(command: str, key: str, get_test_data: Callable[[str], Path]) -> None:
    '''Hash commands MUST print the requested hash of the ROM.'''
    path = get_test_data('240pee.nes')
    result = CliRunner().invoke(info_module.INFO, (command, '--format', INES, '--no-autopatch', str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.output == f'{iNES(path, autopatch=False).hashes[key]}\n'


def test_dump(get_test_data: Callable[[str], Path]) -> None:
    '''The dump command MUST print the YAML information for the ROM.'''
    path = get_test_data('240pee.nes')
    result = CliRunner().invoke(info_module.INFO, ('dump', '--format', INES, '--no-autopatch', str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == yaml.safe_load(iNES(path, autopatch=False).yaml)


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
