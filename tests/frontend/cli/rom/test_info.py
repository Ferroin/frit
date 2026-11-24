# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for ROM information commands.'''

from typing import TYPE_CHECKING
lazy from io import BytesIO
lazy from types import SimpleNamespace

import pytest
lazy import yaml

lazy from click.testing import CliRunner, _NamedTextIOWrapper

lazy import frit.frontend.cli.rom.info as info_module

lazy from frit.core.file.patch.ips import IPSPatch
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
    result = CliRunner().invoke(CLI, ('--units', 'MB', '--output-format', 'yaml', 'rom', 'info',
                                     '--format', INES, '--no-autopatch', str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == iNES(path, autopatch=False).serializable_info


def test_info_skip_hashes(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''The skip flag MUST keep the ROM metadata while bypassing hash computation.'''
    path = get_test_data('240pee.nes')
    expected = iNES(path, autopatch=False).serializable_info
    assert isinstance(expected, dict)
    assert expected['hashes']
    expected['hashes'] = {}

    def fail(self: iNES) -> None:
        pytest.fail('ROM hashes were accessed')

    monkeypatch.setattr(iNES, 'hashes', property(fail))
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'info', '--skip-hashes',
                                     '--format', INES, '--no-autopatch', str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == expected


@pytest.mark.parametrize(('configured', 'options', 'expected'), (
    ('', (), '1.5 KiB'),
    ('cli: {units: iso}\n', (), '1.5 kB'),
    ('cli: {units: iso}\n', ('--units', 'bytes'), '1536.0 B'),
))
def test_info_units(configured: str, options: tuple[str, ...], expected: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Human ROM info MUST apply the selected units while preserving header data and ordinary counts.'''
    config = tmp_path / 'config.yaml'
    config.write_text(f'version: 0\n{configured}')
    output = {
        'file_size': 1536,
        'patches': [{'patched_file_size': 1536, 'records': 1536}],
        'headers': {'sample': {'fields': {'size': 1536}, 'data': {'extra': {'file_size': 1536}}}},
        'header': {'stream_buffer_size': 1536},
    }
    monkeypatch.setattr(info_module, 'get_rom', lambda *args: SimpleNamespace(serializable_info=output))
    rom = tmp_path / 'game.nes'
    rom.touch()
    result = CliRunner().invoke(CLI, ('-c', str(config), *options, 'rom', 'info', str(rom)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    leaves = {line.split('── ', 1)[1] for line in result.stdout.splitlines() if '── ' in line}
    assert f'file_size: {expected}' in leaves
    assert f'patched_file_size: {expected}' in leaves
    for raw in ('records', 'size', 'file_size', 'stream_buffer_size'):
        assert f'{raw}: 1536' in leaves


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



@pytest.mark.parametrize(('terminal', 'output_format', 'options', 'expected'), (
    (True, 'human', (), (
        'Loading plugins', 'Detecting ROM formats', 'Detecting automatic patches', 'Applying Patch', 'Reading ROM', 'Hashing ROM',
    )),
    (True, 'human', ('--format', INES, '--no-autopatch'), ('Loading plugins', 'Reading ROM', 'Hashing ROM')),
    (True, 'human', ('--format', INES, '--no-autopatch', '--skip-hashes'), ('Loading plugins', 'Reading ROM')),
    (False, 'human', (), ()),
    (True, 'yaml', (), ()),
))
def test_info_status(
    terminal: bool, output_format: str, options: tuple[str, ...], expected: tuple[str, ...],
    get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The ROM stages MUST appear on terminal stderr only when they are performed for human output.'''
    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: terminal)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    monkeypatch.setenv('NO_COLOR', '1')
    path = tmp_path / 'game.nes'
    original = get_test_data('240pee.nes').read_bytes()
    modified = original[:-1] + bytes((original[-1] ^ 0xff,))
    path.write_bytes(original)
    path.with_suffix('.ips').write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(modified)))
    result = CliRunner().invoke(CLI, ('--output-format', output_format, 'rom', 'info', *options, str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    stages = ('Loading plugins', 'Detecting ROM formats', 'Detecting automatic patches', 'Applying Patch', 'Reading ROM', 'Hashing ROM')
    assert tuple(stage for stage in stages if stage in result.stderr) == expected
    assert all(stage not in result.stdout for stage in stages)
    assert '\x1b[32m' not in result.stderr
