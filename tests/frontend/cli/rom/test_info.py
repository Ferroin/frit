# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for ROM information commands.'''

from typing import TYPE_CHECKING
lazy import json

lazy from io import BytesIO
lazy from types import SimpleNamespace

import click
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


ALL_HASHES: Final = ('crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc')


@pytest.mark.parametrize(('configured', 'options', 'expected'), (
    ('', ('--hashes', 'crc32,ra_hash'), ('crc32', 'ra_hash')),
    ('', ('--hashes', '-SHA256,-lr_crc'), ('crc32', 'md5', 'sha1', 'ra_hash')),
    ('', ('--hashes', ''), ()),
    ('hashes: [md5]\n', (), ('md5',)),
    ('hashes: [md5]\n', ('--hashes', '+sha1'), ('md5', 'sha1')),
    ('hashes: [md5]\n', ('--hashes', 'crc32'), ('crc32',)),
    ('hashes: []\n', ('--hashes', 'default'), ALL_HASHES),
    ('hashes: []\n', ('--hashes', 'default,-md5'), ('crc32', 'sha1', 'sha256', 'ra_hash', 'lr_crc')),
))
def test_info_hashes(
    configured: str, options: tuple[str, ...], expected: tuple[str, ...], get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''The hashes option MUST select the reported hashes, starting from the configured hashes.'''
    config = tmp_path / 'config.yaml'
    config.write_text(f'version: 0\n{configured}')
    path = get_test_data('240pee.nes')
    full = json.loads(iNES(path, autopatch=False).json)
    result = CliRunner().invoke(CLI, ('-c', str(config), '--output-format', 'json', 'rom', 'info', *options,
                                     '--format', INES, '--no-autopatch', str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    output = yaml.safe_load(result.stdout)
    standard = ('crc32', 'md5', 'sha1', 'sha256')
    expected_hashes = {name: full['hashes'][name] for name in standard if name in expected} | {
        'retroachievements_hash': full['hashes']['retroachievements_hash'] if 'ra_hash' in expected else 'Skipped',
        'libretro_crc': full['hashes']['libretro_crc'] if 'lr_crc' in expected else 'Skipped',
        'components': {
            name: {k: v for k, v in digests.items() if k in expected} for name, digests in full['hashes']['components'].items()
        },
        'container': full['hashes']['container'],
    }
    assert full['hashes']['components']
    assert output == full | {'hashes': expected_hashes}


@pytest.mark.parametrize(('options', 'message'), (
    (('--hashes', 'bogus'), "Unknown hash names: 'bogus'"),
    (('--hashes', 'md5,-default'), "Unknown hash names: 'default'"),
))
def test_info_hashes_invalid(options: tuple[str, ...], message: str, get_test_data: Callable[[str], Path]) -> None:
    '''Unknown hash names MUST be reported as usage errors.'''
    path = get_test_data('240pee.nes')
    result = CliRunner().invoke(CLI, ('rom', 'info', *options, '--format', INES, '--no-autopatch', str(path)))
    assert result.exit_code == click.UsageError.exit_code, result.output
    assert message in result.output


def test_info_skip_hashes_with_hashes(get_test_data: Callable[[str], Path]) -> None:
    '''--skip-hashes MUST take precedence over --hashes.'''
    path = get_test_data('240pee.nes')
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'rom', 'info', '--skip-hashes', '--hashes', 'md5',
                                     '--format', INES, '--no-autopatch', str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.stdout)['hashes'] == {}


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
    monkeypatch.setattr(info_module, 'get_rom', lambda *args: SimpleNamespace(serializable_info_with_hashes=lambda names: output))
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


def test_verify_header_checksum(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''The ROM command MUST report a failed checksum in the patched ROM.'''
    path = get_test_data('240pee_mb.gba')
    patch = tmp_path / 'header.ips'
    # Change the stored header checksum, leaving the bytes that it covers intact.
    offset = 0xBD
    checksum = path.read_bytes()[offset] ^ 1
    patch.write_bytes(b'PATCH' + offset.to_bytes(3, 'big') + b'\x00\x01' + bytes((checksum,)) + b'EOF')
    result = CliRunner().invoke(CLI, (
        '--output-format', 'json', 'rom', 'verify', '--format', 'nintendo-gameboy-advance', '--no-autopatch',
        '--patch', str(patch), str(path),
    ))
    assert result.exit_code == ExitStatus.BAD_ROM, result.output
    checks = {check['check']: check['passed'] for check in json.loads(result.stdout)['checks']}
    assert checks['Header Checksum'] is False
