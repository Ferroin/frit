# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for configuration inspection and editing in the MCP server.'''

from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING
lazy import json
lazy import tomllib

import pytest

lazy import frit.frontend.mcp._configuration as configuration_module

lazy from frit.config import Config, ConfigError
lazy from frit.frontend.mcp._configuration import _same_toml_config, _toml_plugin_settings, serialize_config, update_config

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Self


@dataclass(frozen=True, kw_only=True, slots=True)
class OptionConfig:
    '''Plugin configuration whose option defaults to 1.'''

    option: int = 1

    def __post_init__(self: Self) -> None:
        if self.option < 0:
            raise ValueError('negative option')


@pytest.fixture
def fake_module(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Describe every module as having a configurable plugin `p` and an unconfigurable plugin `q`.'''
    plugins = {'p': SimpleNamespace(config=OptionConfig), 'q': SimpleNamespace(config=None)}
    monkeypatch.setattr(configuration_module, 'describe_module', lambda _module: SimpleNamespace(plugins=plugins))


def test_serialize_unsupported_format() -> None:
    with pytest.raises(ConfigError, match='Unsupported configuration format: ini'):
        serialize_config({}, 'ini')


@pytest.mark.usefixtures('fake_module')
@pytest.mark.parametrize(('old', 'new', 'same'), [
    pytest.param({'m': {'p': {}}}, {'m': {'p': {}}}, True, id='identical'),
    pytest.param({'m': {'p': {}}}, {'m': {'p': {'option': 1}}}, True, id='default'),
    pytest.param({'m': {'p': {}, 'q': {}}}, {'m': {'p': {'option': 1}, 'q': {}}}, True, id='unchanged-plugin'),
    pytest.param({'m': {'p': {}}}, {'m': {'p': {'option': 2}}}, False, id='changed'),
    pytest.param({'m': {}}, {'n': {}}, False, id='module-keys'),
    pytest.param({'m': None}, {'m': {}}, False, id='disabled-module'),
    pytest.param({'m': {'p': {}}}, {'m': {'r': {}}}, False, id='plugin-keys'),
    pytest.param({'m': {'r': {}}}, {'m': {'r': {'option': 1}}}, False, id='undeclared-plugin'),
    pytest.param({'m': {'q': {}}}, {'m': {'q': {'option': 1}}}, False, id='unconfigurable-plugin'),
    pytest.param({'m': {'p': None}}, {'m': {'p': False}}, True, id='disabled-plugin-spelled-false'),
    pytest.param({'m': {'p': True}}, {'m': {'p': {}}}, False, id='non-mapping-options'),
    pytest.param({'m': {'p': {'option': -1}}}, {'m': {'p': {}}}, False, id='invalid-options'),
])
def test_same_toml_config_plugins(old: dict[str, Any], new: dict[str, Any], same: bool) -> None:
    '''Plugin options MUST compare equal only when their validated configurations are equal.'''
    assert _same_toml_config({'version': 0, 'plugins': old}, {'version': 0, 'plugins': new}) is same


def test_same_toml_config_other_settings() -> None:
    assert not _same_toml_config({'version': 0, 'plugins': {}}, {'version': 1, 'plugins': {}})


def test_toml_null_changes_meaning(tmp_path: Path) -> None:
    '''A null whose omission restores a different default MUST be rejected for TOML.'''
    path = tmp_path / 'config.toml'
    path.write_text('version = 0\n')
    with pytest.raises(ConfigError, match=r'TOML cannot represent null at limits\.patch\.max-patch-size'):
        update_config(path, json.dumps({'limits': {'patch': {'max-patch-size': None}}}))
    assert path.read_text() == 'version = 0\n'


def test_toml_null_invalidates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A null whose omission makes the configuration invalid MUST be rejected for TOML.'''
    validate = Config.model_validate
    calls: list[dict[str, Any]] = []

    def model_validate(settings: dict[str, Any], **kwargs: Any) -> Config:
        calls.append(settings)
        if len(calls) > 1:
            raise ValueError('missing option')
        return validate(settings, **kwargs)

    monkeypatch.setattr(configuration_module, 'Config', SimpleNamespace(model_validate=model_validate))
    path = tmp_path / 'config.toml'
    with pytest.raises(ConfigError, match='TOML cannot represent null at dats') as error:
        update_config(path, json.dumps({'dats': None}))
    assert isinstance(error.value.__cause__, ValueError)
    assert calls[1] == {'version': 0}
    assert not path.exists()


def test_toml_plugin_settings_not_mapping() -> None:
    assert _toml_plugin_settings(None) is None


def test_new_toml_file(tmp_path: Path) -> None:
    path = tmp_path / 'sub' / 'config.toml'
    assert update_config(path, json.dumps({'dats': 'roms'})) == []
    assert tomllib.loads(path.read_text()) == {'version': 0, 'dats': 'roms'}


def test_changes_not_object(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match='must be a JSON object'):
        update_config(tmp_path / 'config.json', '[]')


def test_unsupported_existing_format(tmp_path: Path) -> None:
    path = tmp_path / 'config.ini'
    path.write_text('version = 0\n')
    with pytest.raises(ConfigError, match='Unsupported configuration format: ini'):
        update_config(path, '{}')


def test_existing_not_object(tmp_path: Path) -> None:
    path = tmp_path / 'config.yaml'
    path.write_text('- version\n')
    with pytest.raises(ConfigError, match='Configuration must be an object'):
        update_config(path, '{}')


def test_plugin_errors(tmp_path: Path) -> None:
    path = tmp_path / 'config.json'
    with pytest.raises(ConfigError, match='plugins.no.such.module'):
        update_config(path, json.dumps({'plugins': {'no.such.module': {}}}))
    assert not path.exists()


def test_serialization_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def failing(_config: dict[str, Any], _format: str) -> str:
        raise TypeError('unsupported value')

    monkeypatch.setattr(configuration_module, 'serialize_config', failing)
    with pytest.raises(ConfigError, match='Could not serialize the json configuration: unsupported value'):
        update_config(tmp_path / 'config.json', '{}')
