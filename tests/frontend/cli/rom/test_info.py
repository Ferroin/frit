# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for ROM information commands.'''

from typing import TYPE_CHECKING
lazy import json
lazy import os
lazy import zlib

lazy from dataclasses import replace
lazy from io import BytesIO
lazy from types import SimpleNamespace
lazy from zipfile import ZipFile

import click
import pytest
lazy import yaml

lazy from click.testing import CliRunner, _NamedTextIOWrapper

lazy import frit.frontend.cli.rom.info as info_module
lazy import frit.frontend.cli.rom.util as rom_util

lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.formats.nintendo.nes import iNES
lazy from frit.core.plugin import FormatPlugin, ROMInfoCacheAction
lazy from frit.core.rom.hash import Hashes
lazy from frit.frontend._common import rom_environment as rom_environment_module
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Final

    from frit.core.plugin import PluginManager

INES: Final = 'nintendo-entertainment-system-ines'


@pytest.fixture
def clear_environments() -> Iterator[None]:
    '''Forget the kept environments before and after a test that replaces how they are worked out.'''
    rom_environment_module._clear()
    yield
    rom_environment_module._clear()


@pytest.mark.parametrize('options', ((), ('--derived',)))
def test_lrid(options: tuple[str, ...], get_test_data: Callable[[str], Path]) -> None:
    '''The lrid command MUST print the libretro CRC of the ROM, which is also the derived ID for most formats.'''
    path = get_test_data('240pee.nes')
    result = CliRunner().invoke(info_module.lrid, ('--format', INES, '--no-autopatch', *options, str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert result.output == f'{iNES(path, autopatch=False).hashes["libretro_crc"]}\n'


def test_lrid_derived(tmp_path: Path) -> None:
    '''The derived ID of a .love package MUST be the one RetroArch gives .lutro packages.'''
    path = tmp_path / 'game.love'
    with ZipFile(path, 'w') as archive:
        archive.writestr('main.lua', '')
    outputs = [CliRunner().invoke(info_module.lrid, (*options, str(path))).output for options in ((), ('--derived',))]
    assert outputs == [f'{zlib.crc32(path.read_bytes()):08X}|crc\n', '00000000|crc\n']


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


@pytest.mark.parametrize('name', ('gba-ff.gba', '3ds.zcci'))
def test_info_rom_weaver(name: str, get_test_data: Callable[[str], Path]) -> None:
    '''The info command MUST show what the footer of Rom Weaver states.'''
    path = get_test_data(f'trim/rom-weaver-footer-{name}')
    result = CliRunner().invoke(CLI, (
        '--units', 'bytes', '--output-format', 'yaml', 'rom', 'info', '--no-autopatch', '--skip-hashes', str(path),
    ))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    info = yaml.safe_load(result.output)
    size = 0x4_0000 if name.endswith('.gba') else 0x800_0000
    assert (info['full_size'], info['padding_byte'], info['footer_size']) == (size, 0xff, 12)
    assert 0 < info['bytes_removed'] < size


def test_info_skip_hashes(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''The skip flag MUST keep the ROM metadata while bypassing hash computation.'''
    path = get_test_data('240pee.nes')
    expected = iNES(path, autopatch=False).serializable_info
    assert isinstance(expected, dict)
    assert expected['hashes']
    expected['hashes'] = {}

    def fail(*_args: object) -> None:
        pytest.fail('ROM hashes were computed')

    monkeypatch.setattr(Hashes, 'info', property(fail))
    monkeypatch.setattr(Hashes, '__getitem__', fail)
    result = CliRunner().invoke(CLI, ('--output-format', 'yaml', 'rom', 'info', '--skip-hashes',
                                     '--format', INES, '--no-autopatch', str(path)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert yaml.safe_load(result.output) == expected


ALL_HASHES: Final = ('crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc', 'libretro_derived_id')


@pytest.mark.parametrize(('configured', 'options', 'expected'), (
    ('', ('--hashes', 'crc32,ra_hash'), ('crc32', 'ra_hash')),
    ('', ('--hashes', '-SHA256,-lr_crc'), ('crc32', 'md5', 'sha1', 'ra_hash', 'libretro_derived_id')),
    ('', ('--hashes', ''), ()),
    ('hashes: [md5]\n', (), ('md5',)),
    ('hashes: [md5]\n', ('--hashes', '+sha1'), ('md5', 'sha1')),
    ('hashes: [md5]\n', ('--hashes', 'crc32'), ('crc32',)),
    ('hashes: []\n', ('--hashes', 'default'), ALL_HASHES),
    ('hashes: []\n', ('--hashes', 'default,-md5'), ('crc32', 'sha1', 'sha256', 'ra_hash', 'lr_crc', 'libretro_derived_id')),
))
def test_info_hashes(
    configured: str, options: tuple[str, ...], expected: tuple[str, ...], get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''The hashes option MUST select the reported hashes, starting from the configured hashes.'''
    config = tmp_path / 'config.yaml'
    config.write_text(f'version: 1\n{configured}')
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
        'libretro_derived_id': full['hashes']['libretro_derived_id'] if 'libretro_derived_id' in expected else 'Skipped',
        'components': {
            name: {k: v for k, v in digests.items() if k in expected} for name, digests in full['hashes']['components'].items()
        },
        'container': full['hashes']['container'],
    }
    assert full['hashes']['components']
    assert output == full | {'hashes': expected_hashes}


@pytest.mark.parametrize(('hashes', 'derived', 'shown'), (
    (None, 'A|serial', True),
    (None, 'B|crc', False),
    (None, 'Skipped', True),
    ('default', 'B|crc', False),
    ('libretro_derived_id', 'B|crc', True),
    ('sha1, +LibRetro_Derived_ID', 'B|crc', True),
    ('ALL', 'B|crc', True),
    ('all,-libretro_derived_id', 'B|crc', False),
    ('all,-libretro_derived_id', 'Skipped', True),
    ('libretro_derived_id,default', 'B|crc', False),
    ('-lr_crc', 'B|crc', False),
    ('crc32', 'B|crc', False),
))
@pytest.mark.parametrize('output_format', ('human', 'json', 'json-terse', 'yaml', 'shell'))
def test_info_derived_id_shown(
    hashes: str | None, derived: str, shown: bool, output_format: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Human output MUST leave out derived libretro IDs that are the same as the libretro ID unless they were asked for.'''
    config = tmp_path / 'config.yaml'
    config.write_text('version: 1\ncache: {rom: {max-size: 0}}\n')
    ids = {'libretro_crc': 'B|crc', 'libretro_derived_id': derived}
    output = {'hashes': ids | {'components': {}}, 'members': [{'name': 'a', 'hashes': dict(ids)}, 'text']}
    monkeypatch.setattr(rom_util, 'get_rom', lambda *args, **kwargs: SimpleNamespace(serializable_info_with_hashes=lambda names: output))
    rom = tmp_path / 'game.nes'
    rom.touch()
    options = () if hashes is None else ('--hashes', hashes)
    result = CliRunner().invoke(CLI, ('-c', str(config), '--output-format', output_format, 'rom', 'info', *options, str(rom)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    count = 2 if shown or output_format != 'human' else 0
    assert result.stdout.lower().count('libretro_derived_id') == count
    # The information itself, which can be shared with a cache, is not changed.
    assert output['hashes'] == ids | {'components': {}}


@pytest.mark.parametrize(('options', 'shown'), (
    ((), False),
    (('--hashes', 'crc32'), False),
    (('--hashes', '-lr_crc'), True),
    (('--hashes', '-libretro_derived_id'), True),
    (('--hashes', '+libretro_derived_id'), True),
    (('--skip-hashes',), False),
))
def test_info_derived_id_same(options: tuple[str, ...], shown: bool, get_test_data: Callable[[str], Path]) -> None:
    '''Human output for a format with a single libretro ID MUST show the derived one only if it differs or was asked for.'''
    result = CliRunner().invoke(CLI, ('rom', 'info', *options, '--format', INES, '--no-autopatch', str(get_test_data('240pee.nes'))))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert ('libretro_derived_id' in result.stdout) is shown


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
    config.write_text(f'version: 1\ncache: {{rom: {{max-size: 0}}}}\n{configured}')
    output = {
        'file_size': 1536,
        'patches': [{'patched_file_size': 1536, 'records': 1536}],
        'headers': {'sample': {'fields': {'size': 1536}, 'data': {'extra': {'file_size': 1536}}}},
        'header': {'stream_buffer_size': 1536},
    }
    monkeypatch.setattr(rom_util, 'get_rom', lambda *args, **kwargs: SimpleNamespace(serializable_info_with_hashes=lambda names: output))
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
    monkeypatch.setattr(rom_util, 'get_rom', lambda *args, **kwargs: rom)
    monkeypatch.setattr(rom_util, 'open_rom_cache', lambda _config: None)
    monkeypatch.setattr(info_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))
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


def test_verify_valid_rom(get_test_data: Callable[[str], Path]) -> None:
    '''rom verify MUST succeed and report checks for a valid ROM.'''
    result = CliRunner().invoke(CLI, (
        '--output-format', 'json', 'rom', 'verify', '--format', INES, '--no-autopatch', str(get_test_data('240pee.nes')),
    ))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert json.loads(result.stdout)['passed'] is True


def test_info_marks_ambiguous_uncached(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''When get_rom invokes on_ambiguous, rom info MUST still succeed without caching the ambiguous choice.'''
    original = info_module.get_rom

    def wrapped(*args: object, on_ambiguous: Callable[[], None] | None = None, **kwargs: object) -> object:
        if on_ambiguous is not None:
            on_ambiguous()
        return original(*args, on_ambiguous=on_ambiguous, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(rom_util, 'get_rom', wrapped)
    result = CliRunner().invoke(CLI, (
        '--output-format', 'json', 'rom', 'info', '--format', INES, '--skip-hashes', '--no-autopatch', str(get_test_data('240pee.nes')),
    ))
    assert result.exit_code == ExitStatus.SUCCESS, result.output


def test_info_cache_reuses_report_and_selected_hashes(
    get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Repeated ROM info calls MUST reuse reports and compute only newly requested hashes.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(get_test_data('240pee.nes').read_bytes())
    config = tmp_path / 'config.yaml'
    config.write_text('version: 1\ncache: {path: cache, rom: {min-hash-size: 0}}\n')
    args = ('-c', str(config), '--output-format', 'json', 'rom', 'info', '--format', INES, '--no-autopatch')
    runner = CliRunner()
    original_load = rom_util.get_rom
    original_info = iNES.serializable_info_with_hashes
    computed = []

    def observe(self: iNES, names: tuple[str, ...]) -> object:
        computed.append(tuple(names))
        return original_info(self, names)

    def fail(*args: object, **kwargs: object) -> None:
        pytest.fail('Cache hit reopened the ROM')

    monkeypatch.setattr(iNES, 'serializable_info_with_hashes', observe)
    first = runner.invoke(CLI, (*args, '--hashes', 'crc32', str(path)))
    assert first.exit_code == 0, first.output

    monkeypatch.setattr(rom_util, 'get_rom', fail)
    hit = runner.invoke(CLI, (*args, '--hashes', 'crc32', str(path)))
    assert hit.exit_code == 0, hit.output
    assert hit.stdout == first.stdout
    skipped = runner.invoke(CLI, (*args, '--skip-hashes', str(path)))
    assert skipped.exit_code == 0, skipped.output
    assert json.loads(skipped.stdout)['hashes'] == {}

    monkeypatch.setattr(rom_util, 'get_rom', original_load)
    wider = runner.invoke(CLI, (*args, '--hashes', 'crc32,sha1', str(path)))
    assert wider.exit_code == 0, wider.output
    assert computed == [('crc32',), ('crc32', 'sha1')]
    assert json.loads(wider.stdout) == original_info(iNES(path, autopatch=False), ('crc32', 'sha1'))


def test_info_cache_detects_new_automatic_patch(
    get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''Adding a patch after a cache hit MUST invalidate the report.'''
    path = tmp_path / 'game.nes'
    original = get_test_data('240pee.nes').read_bytes()
    modified = original[:-1] + bytes((original[-1] ^ 0xff,))
    path.write_bytes(original)
    config = tmp_path / 'config.yaml'
    config.write_text('version: 1\ncache: {path: cache, rom: {min-hash-size: 0}}\n')
    args = ('-c', str(config), '--output-format', 'json', 'rom', 'info', '--format', INES, '--hashes', 'crc32', str(path))
    runner = CliRunner()
    first = runner.invoke(CLI, args)
    assert first.exit_code == 0, first.output
    assert json.loads(first.stdout)['patches'] == []
    stats = runner.invoke(CLI, ('-c', str(config), '--output-format', 'json', 'cache', 'stat'))
    assert stats.exit_code == 0, stats.output
    assert {key: json.loads(stats.stdout)['rom'][key] for key in ('selection', 'content', 'metadata')} == {
        'selection': 1, 'content': 1, 'metadata': 1,
    }

    path.with_suffix('.ips').write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(modified)))
    patched = runner.invoke(CLI, args)
    assert patched.exit_code == 0, patched.output
    assert len(json.loads(patched.stdout)['patches']) == 1
    assert json.loads(patched.stdout)['hashes']['crc32'] != json.loads(first.stdout)['hashes']['crc32']


@pytest.mark.parametrize(('action', 'expected'), (
    ('default', []),
    ('KEEP', []),
    ('REFRESH_METADATA', [('crc32',)]),
    ('REFRESH_ALL', [('crc32',)]),
))
@pytest.mark.usefixtures('clear_environments')
def test_info_cache_plugin_transition(
    get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str,
    expected: list[tuple[str, ...]],
) -> None:
    '''A plugin transition MUST be able to refresh metadata without recomputing hashes.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(get_test_data('240pee.nes').read_bytes())
    config = tmp_path / 'config.yaml'
    config.write_text('version: 1\ncache: {path: cache, rom: {min-hash-size: 0}}\n')
    args = (
        '-c', str(config), '--output-format', 'json', 'rom', 'info', '--format', INES, '--no-autopatch',
        '--hashes', 'crc32', str(path),
    )
    runner = CliRunner()
    monkeypatch.setattr(rom_environment_module, 'VERSION', '1000.0.0')
    first = runner.invoke(CLI, args)
    assert first.exit_code == 0, first.output
    snapshot = rom_environment_module._snapshot
    serialize = iNES.serializable_info_with_hashes
    selections = []

    def newer(manager: PluginManager) -> object:
        environment, configs = snapshot(manager)
        owner = next(ident for ident, (_, formats) in environment.plugins.items() if INES in formats)
        return replace(environment, versions=environment.versions | {owner: 'new-version'}), configs

    def observe(self: iNES, names: tuple[str, ...]) -> object:
        selections.append(tuple(names))
        report = serialize(self, names)
        assert isinstance(report, dict)
        return report | {'new_metadata': True}

    def transition(self: FormatPlugin, format_id: str, previous: str, current: str) -> ROMInfoCacheAction:
        assert format_id == INES
        assert previous != current == 'new-version'
        return ROMInfoCacheAction[action]

    rom_environment_module._clear()
    monkeypatch.setattr(rom_environment_module, '_snapshot', newer)
    monkeypatch.setattr(iNES, 'serializable_info_with_hashes', observe)
    monkeypatch.setattr(rom_environment_module, 'VERSION', '1000.0.1')
    if action != 'default':
        monkeypatch.setattr(FormatPlugin, 'rom_info_cache_action', transition)
    changed = runner.invoke(CLI, args)
    assert changed.exit_code == 0, changed.output
    assert selections == expected
    original = json.loads(first.stdout)
    current = json.loads(changed.stdout)
    assert current == (original | {'new_metadata': True} if expected else original)

@pytest.mark.parametrize('argument', ('game.nes', 'sub/../game.nes', 'sub/../game.zip#game.nes'))
def test_info_cache_relative_path(
    argument: str, get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Relative ROM and archive paths MUST support cache hits without changing the displayed path.'''
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'sub').mkdir()
    source = tmp_path / 'game.nes'
    original = get_test_data('240pee.nes').read_bytes()
    modified = original[:-1] + bytes((original[-1] ^ 0xff,))
    source.write_bytes(original)
    (tmp_path / 'change.ips').write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(modified)))
    with ZipFile(tmp_path / 'game.zip', 'w') as archive:
        archive.write(source, 'game.nes')
    config = tmp_path / 'config.yaml'
    config.write_text('version: 1\ncache: {path: cache, rom: {min-hash-size: 0}}\n')
    args = (
        '-c', str(config), '--output-format', 'json', 'rom', 'info', '--format', INES, '--no-autopatch',
        '--patch', 'sub/../change.ips', '--hashes', 'crc32', argument,
    )
    runner = CliRunner()
    first = runner.invoke(CLI, args)
    assert first.exit_code == 0, first.output
    assert json.loads(first.stdout)['patches']

    def fail(*args: object, **kwargs: object) -> None:
        pytest.fail('Cache hit reopened the ROM')

    monkeypatch.setattr(rom_util, 'get_rom', fail)
    hit = runner.invoke(CLI, args)
    assert hit.exit_code == 0, hit.output
    assert hit.stdout == first.stdout


def test_info_cache_cue_parent_track(
    get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Parent-relative CUE track paths MUST remain valid dependencies on lookup.'''
    (tmp_path / 'sub').mkdir()
    (tmp_path / 'cache' / 'rom').mkdir(parents=True)
    track_name = '240pTestSuitePS1.bin'
    (tmp_path / track_name).write_bytes(get_test_data(track_name).read_bytes())
    sheet = tmp_path / 'disc.cue'
    sheet.write_text(f'FILE "sub/../{track_name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n')
    config = tmp_path / 'config.yaml'
    config.write_text('version: 1\ncache: {path: cache, rom: {min-hash-size: 0}}\n')
    args = (
        '-c', str(config), '--output-format', 'json', 'rom', 'info', '--format', 'sony-playstation-1-cue',
        '--no-autopatch', '--hashes', 'crc32', str(sheet),
    )
    runner = CliRunner()
    first = runner.invoke(CLI, args)
    assert first.exit_code == 0, first.output

    def fail(*args: object, **kwargs: object) -> None:
        pytest.fail('Parent-relative track caused a cache miss')

    # Unrelated changes to the directory holding the sheet MUST NOT invalidate the entry, even though the missing
    # disc.sbi lookup depends on it.
    (tmp_path / 'unrelated').write_bytes(b'')
    st = tmp_path.stat()
    os.utime(tmp_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    monkeypatch.setattr(rom_util, 'get_rom', fail)
    hit = runner.invoke(CLI, args)
    assert hit.exit_code == 0, hit.output
    assert hit.stdout == first.stdout


def test_info_cache_io_error_falls_back(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A cache that cannot be used MUST NOT change the report or make the command fail.'''
    path = get_test_data('240pee.nes')
    runner = CliRunner()
    outputs = []
    for name in ('healthy', 'broken'):
        config = tmp_path / f'{name}.yaml'
        config.write_text(f'version: 1\ncache: {{path: {name}, rom: {{min-hash-size: 0}}}}\n')
        (tmp_path / name).mkdir()
        if name == 'broken':
            (tmp_path / name / 'rom').write_bytes(b'not a directory')
        for _ in range(2):
            result = runner.invoke(CLI, (
                '-c', str(config), '--output-format', 'json', 'rom', 'info', '--format', INES, '--no-autopatch', '--hashes', 'crc32', str(path),
            ))
            assert result.exit_code == 0, result.output
            outputs.append(result.stdout)
    assert outputs == outputs[:1] * 4


def test_info_cache_ambiguous_format(get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If the user has to choose the format, later commands MUST ask again.'''
    config = tmp_path / 'config.yaml'
    config.write_text('version: 1\ncache: {path: cache, rom: {min-hash-size: 0}}\n')
    original_load = rom_util.get_rom

    def ambiguous(*args: object, on_ambiguous: Callable[[], None], **kwargs: object) -> object:
        on_ambiguous()
        return original_load(*args, on_ambiguous=on_ambiguous, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(rom_util, 'get_rom', ambiguous)
    prefix = ('-c', str(config), '--output-format', 'json')
    result = CliRunner().invoke(CLI, (*prefix, 'rom', 'info', '--hashes', 'crc32', str(get_test_data('240pee.nes'))))
    assert result.exit_code == 0, result.output
    stats = CliRunner().invoke(CLI, (*prefix, 'cache', 'stat'))
    assert {key: json.loads(stats.stdout)['rom'][key] for key in ('selection', 'content')} == {'selection': 0, 'content': 1}


@pytest.mark.parametrize('configured, lower_priority, flag, enabled', (
    (True, False, (), True),
    (False, False, (), False),
    (False, False, ('--raw-fallback',), True),
    (True, True, ('--no-raw-fallback',), False),
))
def test_info_raw_fallback(
    configured: bool, lower_priority: bool, flag: tuple[str, ...], enabled: bool, tmp_path: Path,
) -> None:
    '''An explicit switch MUST override configuration and disabling MUST exclude a reprioritized raw format.'''
    from frit.config import load_plugin_modules
    from frit.config.model import Config
    from frit.core.plugin import PLUGIN_MANAGER
    from frit.core.registry import FORMAT_REGISTRY

    config = tmp_path / 'config.yaml'
    config.write_text(f'version: 1\nraw-fallback: {str(configured).lower()}\ncache: {{path: cache, rom: {{min-hash-size: 0}}}}\n')
    path = tmp_path / 'plain'
    path.touch()
    prefix = ('-c', str(config), '--output-format', 'json')
    plugin = ('frit.core.formats', 'fallback_raw')
    load_plugin_modules(Config(version=1))
    if lower_priority:
        PLUGIN_MANAGER.reload_plugins({plugin: {'priorities': {'unknown-raw': 9998}}})

    try:
        result = CliRunner().invoke(CLI, (*prefix, 'rom', 'info', *flag, str(path)))
        assert result.exit_code == (ExitStatus.SUCCESS if enabled else ExitStatus.AUTODETECTION_FAILED), result.output
        if enabled:
            assert json.loads(result.stdout)['format'] == 'Unrecognized file'
        if lower_priority:
            assert FORMAT_REGISTRY.priority(FORMAT_REGISTRY['unknown-raw']) == 9998
            ordinary = CliRunner().invoke(CLI, (*prefix, 'rom', 'format', 'detect', str(path)))
            assert ordinary.exit_code == ExitStatus.SUCCESS, ordinary.output
            assert 'unknown-raw' in json.loads(ordinary.stdout)
    finally:
        if lower_priority:
            PLUGIN_MANAGER.reload_plugins({plugin: {}})


@pytest.mark.parametrize('extra_file', (False, True))
def test_info_raw_archive(extra_file: bool, tmp_path: Path) -> None:
    '''Raw fallback MUST load a single-member ZIP and preserve the error for multi-file ZIPs.'''
    path = tmp_path / 'unknown.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('file.unknown', b'data')
        if extra_file:
            archive.writestr('readme.txt', b'other')

    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'rom', 'info', str(path)))
    if extra_file:
        assert result.exit_code == ExitStatus.AUTODETECTION_FAILED, result.output
        assert 'the archive holds more than one file' in result.stderr
    else:
        assert result.exit_code == ExitStatus.SUCCESS, result.output
        assert json.loads(result.stdout)['format'] == 'Unrecognized file'
