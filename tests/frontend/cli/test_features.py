# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the features CLI command.'''

from typing import TYPE_CHECKING
lazy import importlib.util
lazy import json

lazy from click.testing import CliRunner

lazy from frit.config import plugins
lazy from frit.core import features as native
lazy from frit.core.plugin import PluginManager
lazy from frit.core.rom.hash import HASH_SELECTORS
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_features_remedies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Expose relevant remedies only, including plugin options omitted from effective configuration.'''
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({
        'version': 0,
        'libretro': {'local-db': 'lr'},
        'retroachievements': {'local-db': 'ra', 'api-key': 'fake-credential'},
        'plugins': {'frit.core.formats': {'nintendo_wii': {'wii_common_key': None}}},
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
    assert 'fake-credential' not in result.stdout
    report = json.loads(result.stdout)
    remedies = report['remedies']
    assert 'frit-core[libarchive]' in remedies['native.libarchive']
    assert 'frit lr fetch' in remedies['dat.libretro_local']
    assert 'frit ra offline' in remedies['dat.retroachievements_local']
    assert 'dat.retroachievements_web_api' not in remedies
    assert 'plugins.frit.core.formats.nintendo_wii.wii_common_key' not in remedies
    assert 'wii_korean_common_key' in remedies['plugins.frit.core.formats.nintendo_wii.wii_korean_common_key']


def test_features_without_dat(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Report and explain unavailable DAT support without probing any DAT sources.'''
    original = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, 'find_spec', lambda name, package=None: None if name == 'frit.dat' else original(name, package))
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'features'))
    assert result.exit_code == 0, result.exception
    report = json.loads(result.stdout)
    assert report['dat'] == {'available': False}
    assert report['hashes'] == list(HASH_SELECTORS)
    assert 'frit-frontend-cli[dat]' in report['remedies']['dat']
