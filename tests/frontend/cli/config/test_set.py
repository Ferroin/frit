# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the `frit config set` CLI command.'''

import sys

from typing import TYPE_CHECKING
lazy import json
lazy import logging.config
lazy import tomllib

import pytest
lazy import yaml

lazy from click.testing import CliRunner

lazy from frit.config import load_config_file
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def no_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Keep logging configuration from being applied to the test process.'''
    monkeypatch.setattr(logging.config, 'dictConfig', lambda _config: None)


def test_set_creates_default_yaml_and_updates_keys(config_home: Path) -> None:
    '''config set MUST create config.yaml when missing, update scalars/lists/plugins, and support --unset.'''
    runner = CliRunner()

    res = runner.invoke(CLI, ('config', 'set', 'cache.rom_info.disk_entries', '2500'))
    assert res.exit_code == 0, res.output
    assert res.stdout == ''
    assert res.stderr == ''

    cfg_file = config_home / 'config.yaml'
    assert cfg_file.is_file()
    assert load_config_file(cfg_file).cache.rom_info.disk_entries == 2500

    # Append single element to unset list (`exclude-formats.rom[]`) and extend (`exclude-formats.rom[+]`).
    res_append = runner.invoke(CLI, ('config', 'set', 'exclude_formats.rom[]', 'nds'))
    assert res_append.exit_code == 0, res_append.output
    res_extend = runner.invoke(CLI, ('config', 'set', 'exclude-formats.rom[+]', 'gba, snes'))
    assert res_extend.exit_code == 0, res_extend.output
    assert load_config_file(cfg_file).exclude_formats.rom == ('nds', 'gba', 'snes')

    # Replace and unset a single list element by index.
    res_idx = runner.invoke(CLI, ('config', 'set', 'exclude-formats.rom[1]', 'nes'))
    assert res_idx.exit_code == 0, res_idx.output
    assert load_config_file(cfg_file).exclude_formats.rom == ('nds', 'nes', 'snes')

    res_pop = runner.invoke(CLI, ('config', 'set', '--unset', 'exclude-formats.rom[-1]'))
    assert res_pop.exit_code == 0, res_pop.output
    assert load_config_file(cfg_file).exclude_formats.rom == ('nds', 'nes')

    # Plugin option with leading-zero numeric string stays a string rather than being parsed as an integer.
    hex_key = '0000' * 8
    res_key = runner.invoke(
        CLI,
        ('config', 'set', 'plugins["frit.core.formats"].nintendo_wii.wii_common_key', hex_key),
    )
    assert res_key.exit_code == 0, res_key.output
    raw = yaml.safe_load(cfg_file.read_text())
    assert raw['plugins']['frit.core.formats']['nintendo_wii']['wii_common_key'] == hex_key

    # Unset section option prunes empty sections.
    res_unset = runner.invoke(CLI, ('config', 'set', '--unset', 'cache.rom-info.disk-entries'))
    assert res_unset.exit_code == 0, res_unset.output
    assert 'cache' not in yaml.safe_load(cfg_file.read_text())


def test_set_explicit_config_file_formats_and_repair(tmp_path: Path) -> None:
    '''config set MUST work with -c on TOML and JSON files, including repairing an invalid single-key file.'''
    runner = CliRunner()

    toml_file = tmp_path / 'custom.toml'
    toml_file.write_text('version = 1\n[logging]\nlevel = "NOT_A_LEVEL"\n')
    res_fix = runner.invoke(CLI, ('-c', str(toml_file), 'config', 'set', 'logging.level', 'warning'))
    assert res_fix.exit_code == 0, res_fix.output
    assert tomllib.loads(toml_file.read_text()) == {'version': 1, 'logging': {'level': 'WARNING'}}

    json_file = tmp_path / 'custom.json'
    json_file.write_text(json.dumps({'version': 1}))
    res_json = runner.invoke(CLI, ('-c', str(json_file), 'config', 'set', 'cli.autopatch', 'false'))
    assert res_json.exit_code == 0, res_json.output
    assert json.loads(json_file.read_text()) == {'version': 1, 'cli': {'autopatch': False}}


def test_set_warnings_and_without_mcp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Unknown disabled MCP tools and unknown plugin IDs MUST emit warnings on stderr without failing.'''
    runner = CliRunner()
    cfg_file = tmp_path / 'config.yaml'
    cfg_file.write_text('version: 1\n')

    res_warn = runner.invoke(CLI, ('-c', str(cfg_file), 'config', 'set', 'mcp.disabled-tools[]', 'not_a_real_tool'))
    assert res_warn.exit_code == 0, res_warn.output
    assert 'Warning:' in res_warn.stderr
    assert 'not_a_real_tool' in res_warn.stderr

    # Simulate frit.frontend.mcp not being installed.
    monkeypatch.setitem(sys.modules, 'frit.frontend.mcp', None)
    res_no_mcp = runner.invoke(CLI, ('-c', str(cfg_file), 'config', 'set', 'cli.units', 'kB'))
    assert res_no_mcp.exit_code == 0, res_no_mcp.output
    assert res_no_mcp.stderr == ''


def test_set_usage_and_validation_errors(tmp_path: Path) -> None:
    '''Usage mistakes MUST exit 2, while invalid configuration edits MUST exit 14 without modifying the file.'''
    runner = CliRunner()
    cfg_file = tmp_path / 'config.yaml'
    original = 'version: 1\n'
    cfg_file.write_text(original)

    both = runner.invoke(CLI, ('-c', str(cfg_file), 'config', 'set', '--unset', 'cli.units', 'iec'))
    assert both.exit_code == 2
    assert 'VALUE cannot be given with --unset' in both.stderr

    neither = runner.invoke(CLI, ('-c', str(cfg_file), 'config', 'set', 'cli.units'))
    assert neither.exit_code == 2
    assert 'Missing argument "VALUE"' in neither.stderr

    bad_val = runner.invoke(CLI, ('-c', str(cfg_file), 'config', 'set', 'cli.units', 'furlongs'))
    assert bad_val.exit_code == ExitStatus.BAD_CONFIGURATION
    assert cfg_file.read_text() == original

    unset_op = runner.invoke(CLI, ('-c', str(cfg_file), 'config', 'set', '--unset', 'hashes[]'))
    assert unset_op.exit_code == ExitStatus.BAD_CONFIGURATION
    assert cfg_file.read_text() == original
