# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the description and checking of plugin modules shared by the frontends.'''

import sys

from dataclasses import dataclass
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from frit.core.plugin import PLUGIN_API_VERSION, FritPlugin
lazy from frit.config import Config
lazy from frit.core.plugin import PluginException, PluginKind, PluginManager, format_plugin
lazy from frit.frontend._common import plugins

if TYPE_CHECKING:
    from typing import Final, NoReturn, Self

#: Name of the synthetic plugin module used by the tests.
MODULE: Final = 'frit_test_common_plugins'
#: Name of a plugin module that cannot be imported.
MISSING: Final = 'frit_test_common_missing'


@dataclass(kw_only=True, frozen=True, slots=True)
class _Config:
    '''Options of the configurable plugin.'''
    size: int = 1
    endpoint: str | None = None

    def __post_init__(self: Self) -> None:
        if self.size < 0:
            raise ValueError('size must not be negative')


class _Configurable(
    FritPlugin[_Config], name='Configurable plugin', config=_Config,
    config_requirements={'endpoint': 'Required for lookups.', 'size': 'Required for sizing.'},
):
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pass


class _Plain(FritPlugin, name='Plain plugin'):
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pass


@pytest.fixture(autouse=True)
def plugin_module(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Make the synthetic plugin module the only plugin module that is available.'''
    module = ModuleType(MODULE)
    vars(module).update(
        FRIT_PLUGIN_API_MIN_VERSION=PLUGIN_API_VERSION,
        FRIT_PLUGIN_MODULE_NAME='Test plugins',
        FRIT_PLUGIN_VERSION='1.0',
        FRIT_PLUGINS=frozendict({'conf': _Configurable, 'plain': _Plain}),
    )
    monkeypatch.setitem(sys.modules, MODULE, module)
    monkeypatch.setattr(plugins, 'PLUGIN_MANAGER', SimpleNamespace(default_modules=(MODULE,)))
    monkeypatch.setattr(plugins, 'discover_plugin_modules', lambda: ())


def _config(settings: dict[str, object]) -> Config:
    return Config.model_validate({'version': 1, 'plugins': settings})


def test_describe_module() -> None:
    '''Plugin modules MUST be described with their plugins.'''
    description = plugins.describe_module(MODULE, available=True)
    assert (description.name, description.version, description.available, description.error) == ('Test plugins', '1.0', True, None)
    assert list(description.plugins) == ['conf', 'plain']
    conf = description.plugins['conf']
    assert (conf.plugin, conf.name, conf.config) == (_Configurable, 'Configurable plugin', _Config)
    assert conf.config_requirements == {'endpoint': 'Required for lookups.', 'size': 'Required for sizing.'}
    assert description.plugins['plain'].config is None


def test_describe_module_errors() -> None:
    '''Modules that cannot be imported, or are not plugin modules, MUST be described with the reason.'''
    missing = plugins.describe_module(MISSING)
    assert missing.error is not None
    assert missing.error.startswith(f"cannot be imported: No module named '{MISSING}'")
    assert missing.plugins == {}
    assert plugins.describe_module('json').error == 'is not a FRIT plugin module'


@pytest.mark.parametrize(('attribute', 'value', 'message'), (
    ('FRIT_PLUGIN_API_MIN_VERSION', 2, f'but version {".".join(map(str, PLUGIN_API_VERSION))} is provided'),
    ('FRIT_PLUGIN_API_MIN_VERSION', True, 'invalid FRIT_PLUGIN_API_MIN_VERSION'),
    ('FRIT_PLUGINS', (), 'is not a FRIT plugin module'),
    ('FRIT_PLUGINS', {'invalid.id': _Plain}, 'invalid ID'),
    ('FRIT_PLUGINS', {'invalid': object}, 'is not a FritPlugin subclass'),
))
def test_invalid_plugin_declarations(
    attribute: str, value: object, message: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Configuration checking and startup MUST reject the same invalid declarations.'''
    monkeypatch.setattr(sys.modules[MODULE], attribute, value)
    manager = PluginManager()
    errors, warnings = plugins.plugin_problems(_config({MODULE: True}))
    assert len(errors) == 1 and message in errors[0]
    assert not warnings
    with pytest.raises(PluginException, match=message):
        manager.load_plugin_module(MODULE)
    assert manager.modules() == manager.plugins() == ()


def test_describe_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Default, advertised, and configured modules MUST be described, in that order, without duplicates.'''
    monkeypatch.setattr(plugins, 'discover_plugin_modules', lambda: ('json', MODULE))
    modules = plugins.describe_modules((MISSING, 'json'))
    assert list(modules) == [MODULE, 'json', MISSING]
    assert [x.available for x in modules.values()] == [True, True, False]


def test_plugin_errors() -> None:
    '''Options that plugins do not accept MUST be reported, while unknown modules and plugins are not checked.'''
    modules = {MODULE: plugins.describe_module(MODULE)}
    assert plugins.plugin_errors({'version': 1}, modules) == []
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


@pytest.mark.parametrize('naming', (False, True))
def test_format_priority_ids(naming: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Configured priorities MUST use the plugin's canonical IDs, without registering formats.'''
    name = f'{MODULE}_formats'
    format_module = ModuleType(name)
    vars(format_module)['FORMATS'] = (SimpleNamespace(ID='naming-id', META=SimpleNamespace(id='format-id')),)

    def registry() -> NoReturn:
        pytest.fail('Configuration validation must not acquire a registry')

    plugin = format_plugin(
        'format', module=MODULE, name='Format test', kind=PluginKind.NAMING if naming else PluginKind.ROM,
        registry=registry, modules=(name,),
    )
    monkeypatch.setattr(sys.modules[MODULE], 'FRIT_PLUGINS', {'format': plugin})

    def check(priorities: dict[str, int]) -> tuple[list[str], list[str]]:
        return plugins.plugin_problems(_config({MODULE: {'format': {'priorities': priorities}}}))

    assert check({}) == ([], [])
    monkeypatch.setitem(sys.modules, name, format_module)
    canonical_id, other_id = ('naming-id', 'format-id') if naming else ('format-id', 'naming-id')
    assert check({canonical_id: 42}) == ([], [])
    errors, warnings = check({canonical_id: 42, other_id: 41, 'unknown': 5})
    assert errors == [f'plugins.{MODULE}.format: Priorities given for formats not provided by the plugin: {other_id}, unknown']
    assert warnings == []


def test_plugin_problems() -> None:
    '''Unusable modules and rejected options MUST be errors, and plugins missing from their module warnings.'''
    config = _config({MODULE: {'conf': {'size': -1}, 'gone': True}, MISSING: True, 'json': True, 'frit_test_off': False})
    errors, warnings = plugins.plugin_problems(config)
    assert errors[0].startswith(f'plugins.{MISSING}: the module cannot be imported:')
    assert errors[1:] == ['plugins.json: the module is not a FRIT plugin module', f'plugins.{MODULE}.conf: size must not be negative']
    assert warnings == [f'plugins.{MODULE}.gone: the module does not provide this plugin']
    assert plugins.plugin_problems(_config({MODULE: True})) == ([], [])


def test_plugin_report() -> None:
    '''The report MUST describe modules and plugins, their status, and which required options are specified.'''
    report = plugins.plugin_report(_config({MODULE: {'conf': {'endpoint': 'x'}, 'plain': False}, MISSING: False}))
    assert list(report) == [MODULE, MISSING]
    assert report[MODULE] == {
        'name': 'Test plugins',
        'version': '1.0',
        'status': 'enabled',
        'plugins': {
            'conf': {
                'name': 'Configurable plugin',
                'status': 'enabled',
                'config_requirements': {
                    'endpoint': {'status': 'specified', 'description': 'Required for lookups.'},
                    'size': {'status': 'unspecified', 'description': 'Required for sizing.'},
                },
            },
            'plain': {'name': 'Plain plugin', 'status': 'disabled', 'config_requirements': {}},
        },
    }
    missing = report[MISSING]
    assert isinstance(missing, dict)
    assert (missing['name'], missing['status'], missing['plugins']) == (None, 'disabled', {})
    assert str(missing['error']).startswith('cannot be imported:')
    disabled = plugins.plugin_report(_config({MODULE: False}))[MODULE]
    assert isinstance(disabled, dict)
    assert {x['status'] for x in disabled['plugins'].values()} == {'disabled'}
