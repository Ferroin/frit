# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the configuration check command.'''

import json
import sys

from dataclasses import dataclass
from types import ModuleType
from typing import TYPE_CHECKING
lazy from pathlib import Path

import pytest

lazy from click.testing import CliRunner, Result

from frit.core.plugin import PLUGIN_API_VERSION, FritPlugin
lazy from frit.core.plugin import PLUGIN_MANAGER
lazy from frit.frontend.cli.config.check import check
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus
lazy from tests.frontend.cli.helpers import log_messages

if TYPE_CHECKING:
    from typing import Final, Self

#: Name of the synthetic plugin module used by the tests.
MODULE: Final = '_frit_test_check_plugins'


@dataclass(kw_only=True, frozen=True, slots=True)
class _Config:
    '''Options of the configurable plugin.'''
    size: int = 1

    def __post_init__(self: Self) -> None:
        if self.size < 0:
            raise ValueError('size must not be negative')


class _Configurable(FritPlugin[_Config], name='Configurable plugin', config=_Config):
    '''Plugin accepting options.'''
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pass


class _Plain(FritPlugin, name='Plain plugin'):
    '''Plugin accepting no options.'''
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pass


@pytest.fixture(autouse=True)
def plugin_module(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Install the synthetic plugin module.'''
    module = ModuleType(MODULE)
    vars(module).update(
        FRIT_PLUGIN_API_MIN_VERSION=PLUGIN_API_VERSION,
        FRIT_PLUGIN_MODULE_NAME='Test plugins',
        FRIT_PLUGIN_VERSION='1.0',
        FRIT_PLUGINS=frozendict({'conf': _Configurable, 'plain': _Plain}),
    )
    monkeypatch.setitem(sys.modules, MODULE, module)


def _check(tmp_path: Path, plugins: dict[str, object]) -> tuple[Path, Result]:
    '''Check a configuration file with `plugins` as its `plugins` section, returning its path and the result.'''
    config = tmp_path / 'frit.json'
    config.write_text(json.dumps({'version': 1, 'plugins': plugins}))
    return config, CliRunner().invoke(CLI, ('-c', str(config), 'config', 'check'))


def test_check_valid(tmp_path: Path) -> None:
    '''A valid configuration file given with `--config-file` MUST be reported as valid.'''
    config = tmp_path / 'frit.toml'
    config.write_text('version = 1\n[logging]\nlevel = "info"\n')
    result = CliRunner().invoke(CLI, ('-c', str(config), 'config', 'check'))
    assert result.exit_code == 0, result.output
    assert result.stdout == f'{config} is valid\n'


@pytest.mark.parametrize('content', ('version: 0\n', 'version: [0\n', 'logging: {}\n'))
def test_check_invalid(content: str, config_home: Path, tmp_path: Path) -> None:
    '''Invalid configuration files MUST be reported on stderr with the BAD_CONFIGURATION exit status.'''
    config = tmp_path / 'frit.yaml'
    config.write_text(content)
    result = CliRunner().invoke(CLI, ('-c', str(config), 'config', 'check'))
    assert result.exit_code == ExitStatus.BAD_CONFIGURATION, result.output
    assert result.stdout == ''
    assert str(config) in result.stderr

    (config_home / 'config.yaml').write_text(content)
    result = CliRunner().invoke(CLI, ('config', 'check'))
    assert result.exit_code == ExitStatus.BAD_CONFIGURATION, result.output
    assert str(config_home / 'config.yaml') in result.stderr


def test_check_plugins_valid(tmp_path: Path) -> None:
    '''Valid plugin settings MUST be accepted without loading the plugin modules.'''
    config, result = _check(tmp_path, {
        MODULE: {'conf': {'size': 2}, 'plain': True},
        # Disabled modules are not imported, so they need not exist.
        '_frit_test_missing_module': False,
    })
    assert result.exit_code == 0, result.output
    assert result.stdout == f'{config} is valid\n'
    assert result.stderr == ''
    assert MODULE not in {x.module for x in PLUGIN_MANAGER.modules()}


def test_check_ds_format_priorities(tmp_path: Path) -> None:
    '''Config check MUST accept priority overrides for formats provided by the DS plugin.'''
    config, result = _check(tmp_path, {'frit.core.formats': {'nintendo_ds': {'priorities': {'nintendo-dsi-tad': 7}}}})
    assert result.exit_code == 0, result.output
    assert result.stdout == f'{config} is valid\n'
    assert result.stderr == ''


def test_check_preferred_extensions(tmp_path: Path) -> None:
    '''Config check MUST accept extensions that files can be written with, and report others.'''
    config, result = _check(tmp_path, {'frit.core.formats': {'nintendo_n64': {'preferred_extensions': {'nintendo-64-native': '.n64'}}}})
    assert result.exit_code == 0, result.output
    assert result.stdout == f'{config} is valid\n'

    _, result = _check(tmp_path, {'frit.core.formats': {'arcade_arcade': {'preferred_extensions': {'arcade': '.7z'}}}})
    assert result.exit_code != 0
    assert "format arcade must be one of .zip, not '.7z'" in result.output


@pytest.mark.parametrize(('plugins', 'messages'), (
    ({MODULE: {'conf': {'size': -1}}}, (f'plugins.{MODULE}.conf: size must not be negative',)),
    ({MODULE: {'plain': {'x': 1}}}, (f'plugins.{MODULE}.plain: the plugin does not accept any options',)),
    ({MODULE: {'conf': {'bad': 1}}}, (f'plugins.{MODULE}.conf: ', "unexpected keyword argument 'bad'")),
    ({'_frit_test_missing_module': True}, ('plugins._frit_test_missing_module: the module cannot be imported: ',)),
    ({'json': {}}, ('plugins.json: the module is not a FRIT plugin module',)),
))
def test_check_plugin_errors(plugins: dict[str, object], messages: tuple[str, ...], tmp_path: Path) -> None:
    '''Plugin modules that cannot be used and plugin options that are not accepted MUST make the file invalid.'''
    config, result = _check(tmp_path, plugins)
    assert result.exit_code == ExitStatus.BAD_CONFIGURATION, result.output
    assert result.stdout == ''
    [(level, text)] = log_messages(result.stderr)
    assert level == 'ERROR'
    assert text.startswith(f'{config}: ')
    for message in messages:
        assert message in result.stderr


def test_check_plugin_errors_all_reported(tmp_path: Path) -> None:
    '''Every problem with the plugin settings MUST be reported, each in its own message.'''
    config, result = _check(tmp_path, {
        MODULE: {'conf': {'size': -1}, 'plain': {'x': 1}, 'gone': True},
        '_frit_test_missing_module': True,
    })
    assert result.exit_code == ExitStatus.BAD_CONFIGURATION, result.output
    messages = log_messages(result.stderr)
    assert messages[0] == ('WARNING', f'{config}: plugins.{MODULE}.gone: the module does not provide this plugin')
    assert messages[1][0] == 'ERROR'
    assert messages[1][1].startswith(f'{config}: plugins._frit_test_missing_module: the module cannot be imported: ')
    assert messages[2:] == [
        ('ERROR', f'{config}: plugins.{MODULE}.conf: size must not be negative'),
        ('ERROR', f'{config}: plugins.{MODULE}.plain: the plugin does not accept any options'),
    ]


def test_check_unknown_plugins(tmp_path: Path) -> None:
    '''Plugins that their module does not provide MUST be reported as warnings without making the file invalid.'''
    config, result = _check(tmp_path, {MODULE: {'gone': {'x': 1}, 'off': False}, '_frit_test_other': False})
    assert result.exit_code == 0, result.output
    assert result.stdout == f'{config} is valid\n'
    assert log_messages(result.stderr) == [
        ('WARNING', f'{config}: plugins.{MODULE}.{plugin_id}: the module does not provide this plugin') for plugin_id in ('gone', 'off')
    ]


def test_check_search(config_home: Path) -> None:
    '''The configuration file found in the user configuration directory MUST be checked when none is given.'''
    (config_home / 'config.json').write_text(json.dumps({'version': 1}))
    for command, arguments in ((CLI, ('config', 'check')), (check, ())):
        result = CliRunner().invoke(command, arguments)
        assert result.exit_code == 0, result.output
        assert result.stdout == f'{config_home / "config.json"} is valid\n'


def test_check_missing(config_home: Path) -> None:
    '''The absence of a configuration file MUST be reported as success.'''
    result = CliRunner().invoke(CLI, ('config', 'check'))
    assert result.exit_code == 0, result.output
    assert result.stdout == 'No configuration file found; the default configuration is used\n'


def test_check_output_format(tmp_path: Path) -> None:
    '''The result MUST be written in the selected output format.'''
    config = tmp_path / 'frit.yaml'
    config.write_text('version: 1\n')
    result = CliRunner().invoke(CLI, ('--output-format', 'json', '-c', str(config), 'config', 'check'))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == f'{config} is valid'


@pytest.mark.parametrize(('mcp', 'warning'), (
    ({'disabled-tools': ['rom_info', 'no_such_tool']}, 'mcp.disabled-tools lists unknown tools: no_such_tool'),
    ({'local-files': False, 'disabled-tools': ['rom_report', 'db_update']}, None),
))
def test_check_disabled_tools(mcp: dict[str, object], warning: str | None, tmp_path: Path) -> None:
    '''Unknown tools in mcp.disabled-tools MUST be warned about, but not tools only available with local files.'''
    config = tmp_path / 'frit.json'
    config.write_text(json.dumps({'version': 1, 'mcp': mcp}))
    result = CliRunner().invoke(CLI, ('-c', str(config), 'config', 'check'))
    assert result.exit_code == 0, result.output
    assert result.stdout == f'{config} is valid\n'
    assert log_messages(result.stderr) == ([] if warning is None else [('WARNING', f'{config}: {warning}')])


def test_check_disabled_tools_without_mcp(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Without the MCP frontend, mcp.disabled-tools MUST NOT be checked.'''
    monkeypatch.setitem(sys.modules, 'frit.frontend.mcp', None)
    config = tmp_path / 'frit.json'
    config.write_text(json.dumps({'version': 1, 'mcp': {'disabled-tools': ['no_such_tool']}}))
    result = CliRunner().invoke(CLI, ('-c', str(config), 'config', 'check'))
    assert result.exit_code == 0, result.output
    assert result.stderr == ''
