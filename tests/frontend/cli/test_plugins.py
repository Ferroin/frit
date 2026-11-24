# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the plugins CLI command.'''

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
lazy import json
lazy import sys

lazy from types import ModuleType

lazy from click.testing import CliRunner

from frit.core.plugin import FritPlugin
lazy from frit.core.plugin import PLUGIN_API_VERSION
lazy from frit.core.version import VERSION
lazy from frit.frontend.cli.config.setup import _plugins as discovery
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Self

    import pytest


def _default() -> str:
    raise AssertionError('Listing plugins must not evaluate configuration defaults.')


@dataclass(kw_only=True, frozen=True, slots=True)
class _Options:
    endpoint: str = field(default_factory=_default)
    port: int | None = None


class _Plugin(
    FritPlugin[_Options],
    name='Test plugin',
    config=_Options,
    config_requirements={'endpoint': 'Required for remote lookup.', 'port': 'Required for a custom port.'},
):
    __slots__ = ()

    def __init__(self: Self, config: _Options) -> None:
        raise AssertionError('Listing plugins must not initialize plugins.')

    def plugin_load(self: Self) -> None:
        raise AssertionError('Listing plugins must not load plugins.')


def test_plugins_reports_configuration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The listing MUST show built-in, advertised, and configured modules and report option presence.'''
    module = ModuleType('frit_test_advertised')
    vars(module).update(
        FRIT_PLUGIN_API_VERSION=PLUGIN_API_VERSION,
        FRIT_PLUGIN_MODULE_NAME='Test module',
        FRIT_PLUGIN_VERSION='test-version',
        FRIT_PLUGINS={'lookup': _Plugin, 'disabled': _Plugin, 'default': _Plugin},
    )
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(discovery, 'discover_plugin_modules', lambda: (module.__name__,))
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({
        'version': 0,
        'plugins': {
            'frit.core.formats': False,
            module.__name__: {'lookup': {'port': None}, 'disabled': None},
            'frit_test_missing': True,
        },
    }))

    result = CliRunner().invoke(CLI, ('-c', str(config), '--output-format', 'json', 'plugins'))
    assert result.exit_code == 0, result.exception
    report = json.loads(result.stdout)

    core = report['frit.core.formats']
    assert (core['version'], core['status']) == (VERSION, 'disabled')
    wii = core['plugins']['nintendo_wii']
    assert wii['status'] == 'disabled'
    assert {requirement['status'] for requirement in wii['config_requirements'].values()} == {'unspecified'}

    advertised = report[module.__name__]
    assert (advertised['name'], advertised['version'], advertised['status']) == ('Test module', 'test-version', 'enabled')
    plugins = advertised['plugins']
    assert {pid: plugin['status'] for pid, plugin in plugins.items()} == {
        'lookup': 'enabled', 'disabled': 'disabled', 'default': 'enabled',
    }
    assert plugins['lookup']['config_requirements'] == {
        'endpoint': {'status': 'unspecified', 'description': 'Required for remote lookup.'},
        'port': {'status': 'specified', 'description': 'Required for a custom port.'},
    }
    assert report['frit_test_missing']['error'].startswith('cannot be imported:')


def test_plugins_human_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The default listing MUST include plugin and option status in readable output.'''
    monkeypatch.setattr(discovery, 'discover_plugin_modules', lambda: ())
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({
        'version': 0,
        'plugins': {'frit.core.formats': {'nintendo_wii': {'wii_common_key': 'test-value'}, 'sony_psp': False}},
    }))
    result = CliRunner().invoke(CLI, ('-c', str(config), 'plugins'))
    assert result.exit_code == 0, result.exception
    for text in ('nintendo_wii', 'sony_psp', 'status: enabled', 'status: disabled', 'status: specified', 'status: unspecified'):
        assert text in result.stdout
    assert 'test-value' not in result.stdout
