# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the `frit config get` CLI command.'''

from typing import TYPE_CHECKING
lazy import json
lazy import logging.config

import pytest
lazy import yaml

lazy from click.testing import CliRunner

lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def no_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Keep logging configuration from being applied to the test process.'''
    monkeypatch.setattr(logging.config, 'dictConfig', lambda _config: None)


def test_get_effective_and_cli_overrides(config_home: Path) -> None:
    '''Default and explicit --effective MUST reflect loaded settings and global CLI overrides.'''
    (config_home / 'config.yaml').write_text(
        'version: 1\ncache:\n  rom-info:\n    disk-entries: 4321\ncli:\n  units: iso\n'
        'plugins:\n  frit.core.formats:\n    nintendo_wii:\n      rvz_compression: lzma2\n',
    )
    runner = CliRunner()

    res_default_mode = runner.invoke(CLI, ('config', 'get', 'cache.rom_info.disk_entries'))
    assert res_default_mode.exit_code == 0, res_default_mode.output
    assert res_default_mode.stdout == '4321\n'

    res_explicit = runner.invoke(CLI, ('--units', 'MiB', '-l', 'info', 'config', 'get', '--effective', 'cli.units'))
    assert res_explicit.exit_code == 0, res_explicit.output
    assert res_explicit.stdout == 'MiB\n'

    res_log = runner.invoke(CLI, ('-l', 'debug', 'config', 'get', '--effective', 'logging.level'))
    assert res_log.exit_code == 0, res_log.output
    assert res_log.stdout == 'DEBUG\n'

    res_plugin = runner.invoke(
        CLI,
        ('config', 'get', 'plugins["frit.core.formats"].nintendo_wii.rvz_compression'),
    )
    assert res_plugin.exit_code == 0, res_plugin.output
    assert res_plugin.stdout == 'lzma2\n'

    res_hash = runner.invoke(CLI, ('config', 'get', 'hashes[0]'))
    assert res_hash.exit_code == 0, res_hash.output
    assert res_hash.stdout == 'crc32\n'


def test_get_output_formats() -> None:
    '''config get MUST respect all --output-format modes for sections, lists, and scalars.'''
    runner = CliRunner()

    res_json = runner.invoke(CLI, ('--output-format', 'json', 'config', 'get', 'concurrency'))
    assert res_json.exit_code == 0, res_json.output
    assert json.loads(res_json.stdout) == {'readers': -1, 'workers': -1}

    res_yaml = runner.invoke(CLI, ('--output-format', 'yaml', 'config', 'get', 'cli'))
    assert res_yaml.exit_code == 0, res_yaml.output
    assert yaml.safe_load(res_yaml.stdout) == {'autopatch': True, 'units': 'iec'}

    res_shell = runner.invoke(CLI, ('--output-format', 'shell', 'config', 'get', 'concurrency'))
    assert res_shell.exit_code == 0, res_shell.output
    assert set(res_shell.stdout.splitlines()) == {'readers: -1', 'workers: -1'}


def test_get_raw_and_default_work_when_config_invalid(config_home: Path) -> None:
    '''--raw and --default MUST bypass full config loading so invalid unrelated settings do not block them.'''
    (config_home / 'config.yaml').write_text('version: 1\nlogging:\n  level: NOT_VALID\ndats: rel/dats\n')
    runner = CliRunner()

    raw_res = runner.invoke(CLI, ('config', 'get', '--raw', 'dats'))
    assert raw_res.exit_code == 0, raw_res.output
    assert raw_res.stdout == 'rel/dats\n'

    def_res = runner.invoke(CLI, ('config', 'get', '--default', 'cli.units'))
    assert def_res.exit_code == 0, def_res.output
    assert def_res.stdout == 'iec\n'

    plugin_def = runner.invoke(
        CLI,
        ('config', 'get', '--default', 'plugins["frit.core.formats"].nintendo_wii.rvz_compression'),
    )
    assert plugin_def.exit_code == 0, plugin_def.output
    assert plugin_def.stdout == 'ZSTD\n'


@pytest.mark.parametrize('flags', (
    ('--effective', '--raw'),
    ('--effective', '--default'),
    ('--raw', '--default'),
    ('--effective', '--raw', '--default'),
))
def test_get_mutually_exclusive_flags(flags: tuple[str, ...]) -> None:
    '''Combining more than one of --effective, --raw, and --default MUST raise a usage error.'''
    result = CliRunner().invoke(CLI, ('config', 'get', *flags, 'version'))
    assert result.exit_code == 2
    assert 'mutually exclusive' in result.stderr


def test_get_errors(config_home: Path) -> None:
    '''Missing raw files, unset raw keys, and invalid key paths MUST exit with status 14.'''
    runner = CliRunner()

    no_file = runner.invoke(CLI, ('config', 'get', '--raw', 'version'))
    assert no_file.exit_code == ExitStatus.BAD_CONFIGURATION
    assert 'No configuration file found' in no_file.stderr

    (config_home / 'config.yaml').write_text('version: 1\n')
    unset_raw = runner.invoke(CLI, ('config', 'get', '--raw', 'cli.units'))
    assert unset_raw.exit_code == ExitStatus.BAD_CONFIGURATION
    assert 'Key cli is not set' in unset_raw.stderr

    unknown_key = runner.invoke(CLI, ('config', 'get', 'cache.no_such_option'))
    assert unknown_key.exit_code == ExitStatus.BAD_CONFIGURATION
    assert "Unknown configuration key 'no_such_option' in cache" in unknown_key.stderr

    write_op = runner.invoke(CLI, ('config', 'get', 'hashes[]'))
    assert write_op.exit_code == ExitStatus.BAD_CONFIGURATION
    assert 'not allowed' in write_op.stderr
