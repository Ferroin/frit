# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the features CLI command.'''

from typing import TYPE_CHECKING, Final
lazy import json

import pytest

lazy from click.testing import CliRunner

lazy from frit.config import features as config_features, plugins
lazy from frit.core import features as native
lazy from frit.core.plugin import PluginManager
lazy from frit.core.rom.hash import OPTIONAL_HASHES, available_hashes
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from pathlib import Path


_CREDENTIAL: Final = 'fake-' * 3


def test_features_remedies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Expose relevant remedies only, including plugin options omitted from effective configuration.'''
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({
        'version': 1,
        'state-dir': str(tmp_path / 'state'),
        'plugins': {
            'frit.core.formats': {'nintendo_wii': {'wii_common_key': None}},
            'frit.core.dat.databases': {'retroachievements': {'api_key': _CREDENTIAL}},
        },
    }))

    def unavailable(name: str) -> None:
        raise ImportError(name)

    monkeypatch.setattr(native, 'import_module', unavailable)
    manager = PluginManager()
    manager.add_default_module('frit.core.formats')
    monkeypatch.setattr(plugins, 'PLUGIN_MANAGER', manager)
    try:
        with manager.activate():
            result = CliRunner().invoke(CLI, ('-c', str(config), '--output-format', 'json', 'features'))
    finally:
        manager.shutdown()
    assert result.exit_code == 0, result.exception
    assert _CREDENTIAL not in result.stdout
    report = json.loads(result.stdout)
    remedies = report['remedies']
    assert report['hashes'] == list(available_hashes())
    assert {key for key in remedies if key.startswith('hashes.')} == {
        f'hashes.{name}' for name in OPTIONAL_HASHES if name not in report['hashes']
    }
    assert 'frit-core[7z]' in remedies['native.7z']
    assert 'frit-core[lha]' in remedies['native.lha']
    assert set(report['dat']) == {'default_source_configured', 'default_source_available', 'remote_supported'}
    assert 'readable DAT file' in remedies['dat.default_source_available']
    assert 'plugins.frit.core.formats.nintendo_wii.wii_common_key' not in remedies
    assert 'wii_korean_common_key' in remedies['plugins.frit.core.formats.nintendo_wii.wii_korean_common_key']


@pytest.mark.usefixtures('missing_optional_hashes')
def test_features_without_optional_hashes() -> None:
    '''Leave out hashes whose optional dependency is missing and explain how to install it.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'features'))
    assert result.exit_code == 0, result.exception
    report = json.loads(result.stdout)
    assert 'blake3' not in report['hashes']
    assert 'xxh3_64' not in report['hashes']
    assert {key: value for key, value in report['remedies'].items() if key.startswith('hashes.')} == {
        'hashes.blake3': 'Install the frit-core[blake3] extra in the environment running FRIT.',
        'hashes.xxh3_64': 'Install the frit-core[xxhash] extra in the environment running FRIT.',
        'hashes.xxh3_128': 'Install the frit-core[xxhash] extra in the environment running FRIT.',
    }


def test_features_without_remote(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Report and explain unavailable remote database access when niquests is not installed.'''
    monkeypatch.setattr(config_features, 'REMOTE_AVAILABLE', False)
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'features'))
    assert result.exit_code == 0, result.exception
    report = json.loads(result.stdout)
    assert report['dat']['remote_supported'] is False
    assert report['hashes'] == list(available_hashes())
    assert 'frit-frontend-cli[remote]' in report['remedies']['dat.remote_supported']
