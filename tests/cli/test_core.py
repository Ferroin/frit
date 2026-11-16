# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the top-level CLI command group.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'click.testing',
    'frit.cli.core',
    'frit.core.formats.nintendo.wii',
    'frit.core.version',
    'importlib',
    'importlib.util',
    'json',
    'logging.config',
    'pathlib',
    'pytest',
    'typing',
    'yaml',
)

import importlib
import importlib.util
import json
import logging.config

from pathlib import Path
from typing import TYPE_CHECKING, cast

import click
import pytest
import yaml

from click.testing import CliRunner

import frit.cli.core as core_module

from frit.cli.core import CLI
from frit.core.formats.nintendo.wii import get_wii_common_key, set_wii_common_key
from frit.core.version import VERSION

if TYPE_CHECKING:
    from typing import Final

    from click import Command, Group


@pytest.fixture
def configs(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    '''Record logging configurations instead of applying them to the test process.'''
    recorded: list[object] = []
    monkeypatch.setattr(logging.config, 'dictConfig', recorded.append)
    return recorded


def _get(value: object, *keys: str) -> object:
    '''Return the value at the path given by `keys` in nested dictionaries.'''
    for key in keys:
        value = cast(dict[str, object], value)[key]
    return value


@pytest.mark.parametrize('arguments', (
    (),
    ('--log-level', 'none'),
    ('--log-file', 'frit.log'),
    ('--log-file', 'frit.log', '--log-level', 'none'),
))
def test_no_logging(arguments: tuple[str, ...], configs: list[object]) -> None:
    '''Logging MUST NOT be configured by default or when the log level is NONE.'''
    result = CliRunner().invoke(CLI, (*arguments, 'version'))
    assert result.exit_code == 0, result.output
    assert result.output == f'frit {VERSION}\n'
    assert configs == []


@pytest.mark.parametrize('level', ('debug', 'INFO', 'Warning', 'ERROR', 'critical'))
def test_logging(level: str, configs: list[object]) -> None:
    '''Specifying a log level MUST configure console logging at that level.'''
    result = CliRunner().invoke(CLI, ('-l', level, 'version'))
    assert result.exit_code == 0, result.output
    assert configs == [{
        'version': 1,
        'formatters': {
            'basic': {
                'format': '%(asctime)s %(levelname)-7s %(name)-20s %(message)s',
                'datefmt': '%Y-%m-%d %H:%M:%S',
            },
        },
        'handlers': {
            'console': {
                'class': 'logging.StreamHandler',
                'formatter': 'basic',
                'level': level.upper(),
            },
        },
        'root': {
            'handlers': ['console'],
            'level': level.upper(),
        },
        'disable_existing_loggers': False,
    }]


@pytest.mark.parametrize('level', ('debug', 'INFO', 'Warning', 'ERROR', 'critical'))
def test_logging_file(level: str, configs: list[object], tmp_path: Path) -> None:
    '''Specifying a log file and level MUST configure file logging at that level and console logging for errors.'''
    log_file = tmp_path / 'frit.log'
    result = CliRunner().invoke(CLI, ('-l', level, '--log-file', str(log_file), 'version'))
    assert result.exit_code == 0, result.output
    assert configs == [{
        'version': 1,
        'formatters': {
            'basic': {
                'format': '%(asctime)s %(levelname)-7s %(name)-20s %(message)s',
                'datefmt': '%Y-%m-%d %H:%M:%S',
            },
        },
        'handlers': {
            'console': {
                'class': 'logging.StreamHandler',
                'formatter': 'basic',
                'level': 'ERROR',
            },
            'file': {
                'class': 'logging.FileHandler',
                'filename': log_file,
                'formatter': 'basic',
                'level': level.upper(),
            },
        },
        'root': {
            'handlers': ['console', 'file'],
            'level': 'ERROR' if level.upper() == 'CRITICAL' else level.upper(),
        },
        'disable_existing_loggers': False,
    }]


def test_log_file_directory(tmp_path: Path) -> None:
    '''Specifying a directory as a log file MUST be rejected.'''
    result = CliRunner().invoke(CLI, ('--log-file', str(tmp_path), 'version'))
    assert result.exit_code == 2


def test_lazy_commands() -> None:
    '''The top-level group MUST provide the config, container, patch, rom, and version commands.'''
    result = CliRunner().invoke(CLI, ('help',))
    assert result.exit_code == 0, result.output
    for name in ('config', 'container', 'help', 'patch', 'rom', 'version'):
        assert f'\n  {name} ' in result.output


@pytest.mark.parametrize(('arguments', 'expected'), (
    ((), f'frit {VERSION}\n'),
    (('--output-format', 'human'), f'frit {VERSION}\n'),
    (('--output-format', 'YAML'), f"--- 'frit {VERSION}'\n...\n"),
    (('--output-format', 'json'), json.dumps(f'frit {VERSION}') + '\n'),
    (('--output-format', 'json-terse'), json.dumps(f'frit {VERSION}') + '\n'),
))
def test_output_format(arguments: tuple[str, ...], expected: str) -> None:
    '''The global output format option MUST default to human and apply to subcommand output.'''
    result = CliRunner().invoke(CLI, (*arguments, 'version'))
    assert result.exit_code == 0, result.output
    assert result.stdout == expected


def test_output_format_structured() -> None:
    '''Structured output in every format MUST describe the same data as the human-friendly YAML output.'''
    human = yaml.safe_load(CliRunner().invoke(CLI, ('rom', 'format', 'list')).stdout)
    for output_format, load in (('yaml', yaml.safe_load), ('json', json.loads), ('json-terse', json.loads)):
        result = CliRunner().invoke(CLI, ('--output-format', output_format, 'rom', 'format', 'list'))
        assert result.exit_code == 0, result.output
        assert load(result.stdout) == human


def test_output_format_invalid() -> None:
    '''Unsupported output formats MUST be rejected.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'toml', 'version'))
    assert result.exit_code == 2


def test_config_file_logging(configs: list[object], tmp_path: Path) -> None:
    '''Logging settings from a configuration file given with `--config-file` MUST be used as defaults.'''
    config = tmp_path / 'frit.toml'
    config.write_text('version = 0\n[logging]\nlevel = "info"\nfile = "frit.log"\n')
    result = CliRunner().invoke(CLI, ('--config-file', str(config), 'version'))
    assert result.exit_code == 0, result.output
    assert len(configs) == 1
    assert _get(configs[0], 'root', 'level') == 'INFO'
    assert _get(configs[0], 'handlers', 'file', 'filename') == tmp_path / 'frit.log'


def test_config_file_search(configs: list[object], config_home: Path) -> None:
    '''A configuration file in the user configuration directory MUST be used when `--config-file` is not given.'''
    (config_home / 'config.yaml').write_text('version: 0\nlogging:\n  level: warning\n')
    result = CliRunner().invoke(CLI, ('version',))
    assert result.exit_code == 0, result.output
    assert len(configs) == 1
    assert _get(configs[0], 'root', 'level') == 'WARNING'


def test_config_file_override(configs: list[object], config_home: Path, tmp_path: Path) -> None:
    '''`-c` MUST replace the search, and command line options MUST take precedence over the configuration file.'''
    (config_home / 'config.yaml').write_text('version: 0\nlogging:\n  level: warning\n')
    config = tmp_path / 'frit.json'
    config.write_text(json.dumps({'version': 0, 'logging': {'level': 'debug', 'file': str(tmp_path / 'a.log')}}))

    result = CliRunner().invoke(CLI, ('-c', str(config), 'version'))
    assert result.exit_code == 0, result.output
    assert _get(configs[0], 'root', 'level') == 'DEBUG'

    configs.clear()
    log_file = tmp_path / 'b.log'
    result = CliRunner().invoke(CLI, ('-c', str(config), '-l', 'error', '--log-file', str(log_file), 'version'))
    assert result.exit_code == 0, result.output
    assert _get(configs[0], 'root', 'level') == 'ERROR'
    assert _get(configs[0], 'handlers', 'file', 'filename') == log_file

    configs.clear()
    result = CliRunner().invoke(CLI, ('-c', str(config), '-l', 'none', 'version'))
    assert result.exit_code == 0, result.output
    assert configs == []


@pytest.mark.parametrize('content', ('version: 1\n', 'version: [0\n', 'logging: {}\n'))
def test_config_file_invalid(content: str, config_home: Path, tmp_path: Path) -> None:
    '''Invalid configuration files MUST be rejected, whether given explicitly or found by searching.'''
    config = tmp_path / 'frit.yaml'
    config.write_text(content)
    result = CliRunner().invoke(CLI, ('-c', str(config), 'version'))
    assert result.exit_code == 2
    assert str(config) in result.output

    (config_home / 'config.yaml').write_text(content)
    result = CliRunner().invoke(CLI, ('version',))
    assert result.exit_code == 2


def test_config_file_missing(tmp_path: Path) -> None:
    '''Nonexistent configuration files and directories given with `--config-file` MUST be rejected.'''
    for path in (tmp_path / 'missing.yaml', tmp_path):
        result = CliRunner().invoke(CLI, ('--config-file', str(path), 'version'))
        assert result.exit_code == 2


_ROM_PATCHING_COMMANDS: Final = (('rom', 'convert'), *(('rom', 'info', x) for x in ('dump', 'crc', 'md5', 'sha1', 'sha256', 'rahash', 'lrid')))


def _get_command(path: tuple[str, ...]) -> Command:
    '''Look up a CLI command by its path of command names.'''
    command: Command = CLI
    for name in path:
        command = cast('Command', cast('Group', command).get_command(click.Context(command), name))
    return command


@pytest.mark.parametrize('path', (('rom', 'format', 'detect'), *_ROM_PATCHING_COMMANDS))
def test_exclude_rom_formats_option(path: tuple[str, ...]) -> None:
    '''Every command that uses ROM formats MUST accept `--exclude-rom-formats`, without a short form.'''
    (param,) = (x for x in _get_command(path).params if x.name == 'exclude_rom_formats')
    assert param.opts == ['--exclude-rom-formats']
    assert param.secondary_opts == []


@pytest.mark.parametrize('path', (
    *_ROM_PATCHING_COMMANDS,
    ('patch', 'format', 'detect'),
    ('patch', 'info'),
    ('patch', 'check'),
    ('patch', 'apply'),
    ('patch', 'convert'),
    ('patch', 'auto', 'list'),
    ('patch', 'auto', 'apply'),
))
def test_exclude_patch_formats_option(path: tuple[str, ...]) -> None:
    '''Every command that uses patch formats MUST accept `--exclude-patch-formats`, without a short form.'''
    (param,) = (x for x in _get_command(path).params if x.name == 'exclude_patch_formats')
    assert param.opts == ['--exclude-patch-formats']
    assert param.secondary_opts == []


@pytest.mark.parametrize('path', (
    *_ROM_PATCHING_COMMANDS,
    ('rom', 'format', 'detect'),
    ('patch', 'auto', 'list'),
    ('patch', 'auto', 'apply'),
    ('container', 'format', 'detect'),
    ('container', 'info'),
))
def test_exclude_container_formats_option(path: tuple[str, ...]) -> None:
    '''Every command that detects containers MUST accept `--exclude-container-formats`, without a short form.'''
    (param,) = (x for x in _get_command(path).params if x.name == 'exclude_container_formats')
    assert param.opts == ['--exclude-container-formats']
    assert param.secondary_opts == []


def test_wii_common_key_from_config(tmp_path: Path) -> None:
    '''CLI MUST set the Wii Common Key from `keys.wii-common-key` and clear it when unset.'''
    key_hex = '00112233445566778899aabbccddeeff'
    cfg = tmp_path / 'config.yaml'
    cfg.write_text(f'version: 0\nkeys:\n  wii-common-key: {key_hex}\n')
    try:
        result = CliRunner().invoke(CLI, ('-c', str(cfg), 'version'))
        assert result.exit_code == 0, result.output
        assert get_wii_common_key() == bytes.fromhex(key_hex)

        empty_cfg = tmp_path / 'empty.yaml'
        empty_cfg.write_text('version: 0\n')
        result = CliRunner().invoke(CLI, ('-c', str(empty_cfg), 'version'))
        assert result.exit_code == 0, result.output
        assert get_wii_common_key() is None
    finally:
        set_wii_common_key(None)


def test_dat_command_group_availability(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The `dat` command group MUST be available only when `frit.dat` is installed.'''
    assert 'dat' in CLI.lazy_commands
    orig_find_spec = importlib.util.find_spec

    try:
        monkeypatch.setattr(importlib.util, 'find_spec', lambda name: None if name == 'frit.dat' else orig_find_spec(name))
        reloaded = importlib.reload(core_module)
        assert 'dat' not in reloaded.CLI.lazy_commands
    finally:
        monkeypatch.undo()
        importlib.reload(core_module)
