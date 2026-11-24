# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the plugin handling of the configuration editor.'''

import sys

from dataclasses import dataclass, field
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING
lazy import importlib.util

lazy from pathlib import Path

import pytest
lazy import yaml

lazy from click.testing import CliRunner, Result

from frit.core.plugin import PLUGIN_API_VERSION, FormatPlugin, FritPlugin, PluginKind
lazy from frit.config import Config
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.frontend.cli.config.setup import _plugins as plugins
lazy from frit.frontend.cli.config.setup._document import options
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from typing import Final, Self

#: Name of the synthetic plugin module used by the tests.
MODULE: Final = 'frit_test_edit_plugins'
#: Name of a plugin module that cannot be imported.
MISSING: Final = 'frit_test_edit_missing'


@dataclass(kw_only=True, frozen=True, slots=True)
class _Config:
    '''Options of the configurable plugin.'''
    size: int = field(default=1, doc='Size of things.')
    key: str | None = field(default=None, repr=False, doc='A secret key.')
    undocumented: int = 0

    def __post_init__(self: Self) -> None:
        if self.size < 0:
            raise ValueError('size must not be negative')


class _Configurable(FritPlugin[_Config], name='Configurable plugin', config=_Config):
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pass


class _Format(
    FormatPlugin[_Config],
    name='Test format plugin',
    config=_Config,
    kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY,
    modules=(MODULE,),
):
    __slots__ = ()


class _Plain(FritPlugin, name='Plain plugin'):
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pass


@pytest.fixture(autouse=True)
def plugin_module(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Make the synthetic plugin module the only plugin module that is available.'''
    module = ModuleType(MODULE)
    for name, value in (
        ('FRIT_PLUGIN_API_VERSION', PLUGIN_API_VERSION),
        ('FRIT_PLUGIN_MODULE_NAME', 'Test plugins'),
        ('FRIT_PLUGIN_VERSION', '1.0'),
        ('FRIT_PLUGINS', frozendict({'conf': _Configurable, 'plain': _Plain})),
    ):
        setattr(module, name, value)
    monkeypatch.setitem(sys.modules, MODULE, module)
    monkeypatch.setattr(plugins, 'PLUGIN_MANAGER', SimpleNamespace(default_modules=(MODULE,)))
    monkeypatch.setattr(plugins, 'discover_plugin_modules', lambda: ())


def _run(path: Path, *lines: str) -> Result:
    '''Run the menu editor on `path` with `lines` as input, starting in the plugins menu.'''
    top = next(str(i) for i, x in enumerate(options(Config), 1) if x.key == 'plugins')
    return CliRunner().invoke(CLI, ('config', 'setup', str(path)), input=''.join(f'{x}\n' for x in (top, *lines)))


def _saved(path: Path) -> object:
    return yaml.safe_load(path.read_text()).get('plugins')


def test_describe_module() -> None:
    '''Plugin modules MUST be described with their plugins and the options of the plugins.'''
    description = plugins.describe_module(MODULE, available=True)
    assert (description.name, description.version, description.available, description.error) == ('Test plugins', '1.0', True, None)
    assert list(description.plugins) == ['conf', 'plain']
    conf = description.plugins['conf']
    assert (conf.name, conf.config, [x.key for x in conf.options]) == ('Configurable plugin', _Config, ['size', 'key', 'undocumented'])
    assert description.plugins['plain'].options == ()
    assert description.plugins['plain'].config is None


def test_describe_module_errors() -> None:
    '''Modules that cannot be imported, or are not plugin modules, MUST be described with the reason.'''
    missing = plugins.describe_module(MISSING)
    assert missing.error is not None
    assert missing.error.startswith(f"cannot be imported: No module named '{MISSING}'")
    assert missing.plugins == {}
    assert plugins.describe_module('json').error == 'is not a FRIT plugin module'


@pytest.mark.parametrize('dat', (True, False))
def test_describe_modules(monkeypatch: pytest.MonkeyPatch, dat: bool) -> None:
    '''Default, advertised, and configured modules MUST be described, in that order, without duplicates.'''
    monkeypatch.setattr(plugins, 'discover_plugin_modules', lambda: ('json', MODULE))
    if not dat:
        monkeypatch.setattr(importlib.util, 'find_spec', lambda name: None)
    modules = plugins.describe_modules((MISSING, 'json'))
    assert list(modules) == [MODULE, 'json', MISSING]
    assert [x.available for x in modules.values()] == [True, True, False]


def test_states() -> None:
    '''The states of modules and plugins MUST follow their settings and the settings of their modules.'''
    doc: dict[str, object] = {'plugins': {'a': False, 'b': True, 'c': {}, 'd': {'x': {'size': 1}, 'y': False, 'z': True}}}
    assert [plugins.module_state(doc, x) for x in 'abcde'] == [
        plugins.State.DISABLED, plugins.State.ENABLED, plugins.State.ENABLED, plugins.State.CONFIGURED, plugins.State.DEFAULT,
    ]
    assert plugins.plugin_state(doc, 'a', 'x') is plugins.State.MODULE_DISABLED
    assert plugins.plugin_state(doc, 'b', 'x') is plugins.State.DEFAULT
    assert [plugins.plugin_state(doc, 'd', x) for x in 'xyzw'] == [
        plugins.State.CONFIGURED, plugins.State.DISABLED, plugins.State.ENABLED, plugins.State.DEFAULT,
    ]


def test_plugin_errors() -> None:
    '''Options that plugins do not accept MUST be reported, while unknown modules and plugins are not checked.'''
    modules = {MODULE: plugins.describe_module(MODULE)}
    assert plugins.plugin_errors({'version': 0}, modules) == []
    assert plugins.plugin_errors({'plugins': {MODULE: True, 'other': {'conf': {'bad': 1}}}}, modules) == []
    doc: dict[str, object] = {'plugins': {MODULE: {'conf': {'size': -1}, 'plain': {'x': 1}, 'gone': {'x': 1}}}}
    assert plugins.plugin_errors(doc, modules) == [
        f'plugins.{MODULE}.conf: size must not be negative',
        f'plugins.{MODULE}.plain: the plugin does not accept any options',
    ]
    assert plugins.plugin_errors({'plugins': {MODULE: {'conf': True, 'plain': {}}}}, modules) == []
    unknown = plugins.plugin_errors({'plugins': {MODULE: {'conf': {'bad': 1}}}}, modules)
    assert len(unknown) == 1
    assert "unexpected keyword argument 'bad'" in unknown[0]


def test_menu_lists_plugins(tmp_path: Path) -> None:
    '''The plugins menu MUST list the available modules, their plugins, and the options of the plugins with descriptions.'''
    result = _run(tmp_path / 'config.yaml', '1', '1', 'b', '2', 'b', 'b', 'b', 'q')
    assert result.exit_code == 0, result.output
    output = '\n'.join(line.rstrip() for line in result.output.splitlines())
    assert f'1) {MODULE} = enabled (default)\n   Test plugins 1.0\n' in output
    assert f'plugins.{MODULE}: Test plugins 1.0\n  Module: enabled (default)\n' in output
    assert '1) conf = enabled (default)\n   Configurable plugin\n' in output
    assert '2) plain = enabled (default)\n   Plain plugin (no options)\n' in output
    assert f'plugins.{MODULE}.conf: Configurable plugin\n  Plugin: enabled (default)\n' in output
    assert '1) size = 1 (default)\n   Size of things.\n' in output
    assert '2) key = unset (default)\n   A secret key.\n' in output
    assert '3) undocumented = 0 (default)\n  e) enable' in output


def test_menu_plugin_options(tmp_path: Path) -> None:
    '''Plugin options MUST be set and validated, and secret options MUST NOT be shown.'''
    path = tmp_path / 'config.yaml'
    result = _run(path, '1', '1', '1', '-1', '1', '5', '2', 'k3y-value', '3', '7', 's', 'b', 'b', 'b', 'q')
    assert result.exit_code == 0, result.output
    output = '\n'.join(line.rstrip() for line in result.output.splitlines())
    assert f'Invalid value:\nplugins.{MODULE}.conf: size must not be negative' in output
    assert '2) key = <hidden>\n' in output
    assert 'k3y-value' not in output
    assert 'Value (hidden):' in output
    assert f'{MODULE}.conf.undocumented\n  Default: 0\n' in output
    assert _saved(path) == {MODULE: {'conf': {'size': 5, 'key': 'k3y-value', 'undocumented': 7}}}


def test_menu_format_plugin_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Format plugin keys MUST be visible in the menu and editable with a visible prompt.'''
    monkeypatch.setattr(sys.modules[MODULE], 'FRIT_PLUGINS', frozendict({'format': _Format}))
    path = tmp_path / 'config.yaml'
    result = _run(path, '1', '1', '2', 'test value', '2', '', 's', 'q')
    assert result.exit_code == 0, result.output
    output = '\n'.join(line.rstrip() for line in result.output.splitlines())
    assert '2) key = test value\n' in output
    assert '  Current: test value\n' in output
    assert 'Value (hidden):' not in output
    assert _saved(path) == {MODULE: {'format': {'key': 'test value'}}}


def test_menu_module_state(tmp_path: Path) -> None:
    '''Modules MUST be enabled, disabled, and reset, asking before plugin settings are removed.'''
    path = tmp_path / 'config.yaml'
    result = _run(path, '1', 'd', 'e', '2', 'd', 'b', 'd', 'n', 's', 'd', 'y', 's', 'r', 'b', 'b', 's', 'q')
    assert result.exit_code == 0, result.output
    # The menu is shown again after each save, while the module is still disabled.
    assert result.output.count('  Module: disabled\n') == 3
    assert '  Module: enabled\n' in result.output
    assert result.output.count(f'Disabling {MODULE} removes the settings of its plugins. Continue?') == 2
    assert result.output.count(f'Saved {path}') == 3
    assert yaml.safe_load(path.read_text()) == {'version': 0}


def test_menu_enable_configured_module(tmp_path: Path) -> None:
    '''Enabling a module with plugin settings MUST keep them.'''
    (path := tmp_path / 'config.yaml').write_text(f'version: 0\nplugins:\n  {MODULE}:\n    plain: false\n')
    result = _run(path, '1', 'e', 'b', 'b', 'q')
    assert result.exit_code == 0, result.output
    assert '(modified)' not in result.output


def test_menu_plugin_state(tmp_path: Path) -> None:
    '''Plugins MUST be enabled, disabled, and reset, asking before their options are removed.'''
    path = tmp_path / 'config.yaml'
    result = _run(path, '1', '1', 'd', 'e', '1', '2', 'e', 'd', 'n', 'd', 'y', 'r', 'b', 'b', 'b', 's', 'q')
    assert result.exit_code == 0, result.output
    assert result.output.count('  Plugin: disabled\n  Setting an option enables the plugin.\n') == 2
    assert result.output.count('  Plugin: enabled, with settings\n') == 3
    assert 'Disabling conf removes its options. Continue?' in result.output
    assert yaml.safe_load(path.read_text()) == {'version': 0}


def test_menu_plugin_of_disabled_module(tmp_path: Path) -> None:
    '''Plugins of disabled modules MUST NOT be disabled on their own, and enabling them MUST enable the module.'''
    (path := tmp_path / 'config.yaml').write_text(f'version: 0\nplugins:\n  {MODULE}: false\n')
    result = _run(path, '1', '2', 'd', 'b', '1', 'e', 'b', 'b', 'b', 's', 'q')
    assert result.exit_code == 0, result.output
    assert f'{MODULE} is disabled, so all of its plugins are.' in result.output
    assert '  Plugin: disabled with its module\n  Setting an option enables the plugin and its module.\n' in result.output
    assert '  Plugin: disabled with its module\n  e) enable' in result.output
    assert _saved(path) == {MODULE: {'conf': True}}


def test_menu_add_module(tmp_path: Path) -> None:
    '''Modules MUST be added by name, asking before adding modules that cannot be loaded.'''
    path = tmp_path / 'config.yaml'
    result = _run(
        path,
        'a', '', 'a', MODULE, 'b', 'a', MISSING, 'n', 'a', MISSING, 'y',
        'a', '', 'a', 'p1', '{x: 1}', 'e', 'b', 'b', 's', 'q',
    )
    assert result.exit_code == 0, result.output
    assert f'{MISSING} cannot be imported: No module named' in result.output
    assert ' '.join(result.output.split()).count('Add it anyway?') == 2
    assert f'plugins.{MISSING}: this module cannot be imported' in result.output
    assert '  Module: not loaded (not listed)\n' in result.output
    assert 'The module does not provide this plugin, so its options are not known.' in result.output
    assert any(line.rstrip() == f'2) {MISSING} = enabled, with settings' for line in result.output.splitlines())
    assert _saved(path) == {MISSING: {'p1': {'x': 1}}}


def test_menu_unknown_plugin(tmp_path: Path) -> None:
    '''Settings of plugins that the module does not provide MUST be listed and edited as YAML.'''
    (path := tmp_path / 'config.yaml').write_text(f'version: 0\nplugins:\n  {MODULE}:\n    gone: true\n')
    result = _run(path, '1', '3', 'null', '3', '-', 'b', 'b', 's', 'q')
    assert result.exit_code == 0, result.output
    output = '\n'.join(line.rstrip() for line in result.output.splitlines())
    assert '3) gone = enabled\n   Not provided by the module.\n' in output
    assert 'Invalid value: null' in result.output
    assert _saved(path) is None


def test_menu_fix_one_problem_at_a_time(tmp_path: Path) -> None:
    '''Changes MUST be accepted if they add no problems, so that invalid files can be fixed one problem at a time.'''
    (path := tmp_path / 'config.yaml').write_text(f'version: 0\nplugins:\n  {MODULE}:\n    conf: {{size: -1}}\n    plain: {{x: 1}}\n')
    result = _run(path, '1', '1', '1', '2', 'b', 's', '2', 'r', 'b', 'b', 's', 'q')
    assert result.exit_code == 0, result.output
    assert 'The configuration is not valid, and must be fixed before it can be saved:' in result.output
    assert f'The configuration is not valid and was not saved:\nplugins.{MODULE}.plain:' in result.output
    assert _saved(path) == {MODULE: {'conf': {'size': 2}}}
