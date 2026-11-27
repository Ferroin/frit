# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for optional feature reporting.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast
lazy import sys

lazy from types import ModuleType, SimpleNamespace

import pytest

from frit.core.plugin import FritPlugin
from tests.helpers import requires_native
lazy from frit.config import Config
lazy from frit.config.features import feature_report
lazy from frit.config.plugins import load_plugin_modules
lazy from frit.core import features as native
lazy from frit.core.plugin import PLUGIN_API_VERSION, PluginManager
lazy from frit.core.rom.hash import HASH_SELECTORS

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Self


_CREDENTIAL: Final = 'fake-' * 3


@dataclass(kw_only=True, frozen=True, slots=True)
class _Options:
    endpoint: str | None = None
    token: str | None = None


class _Plugin(
    FritPlugin[_Options],
    name='Feature test',
    config=_Options,
    config_requirements={'endpoint': 'Remote lookup.', 'token': 'Authentication.'},
):
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        pytest.fail('Feature reporting must not load plugins.')


def test_native_availability(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Report each compiled extension, including one that fails to import.'''
    failure = 'frit.native.7z._seven_zip'
    imports = []

    def probe(name: str) -> SimpleNamespace:
        imports.append(name)
        if name == failure:
            raise ImportError('missing shared library')
        return SimpleNamespace(crypto_implementations=lambda: {'aes': 'generic'})

    monkeypatch.setattr(native, 'import_module', probe)
    report = native.native_features()
    assert {name: status['available'] for name, status in report.items()} == {
        '7z': False, 'lha': True, 'libchdr': True, 'dolphin': True, 'ecm': True, 'zip': True,
    }
    assert set(imports) == {
        failure, 'frit.native.lhasa._lhasa', 'frit.native.chd._chd', 'frit.native.dolphin._dolphin', 'frit.native.ecm._ecm', 'frit.native.zip._zip',
    }
    # Only extensions that select implementations for the processor report them.
    assert {name for name, status in report.items() if 'acceleration' in status} == {'dolphin'}
    assert report['dolphin']['acceleration'] == {'aes': 'generic'}


@requires_native('dolphin')
def test_native_acceleration() -> None:
    '''Report the implementations that the installed dolphin extension uses.'''
    from frit.native import dolphin

    report = native.native_features()['dolphin']
    assert report['available']
    assert report['acceleration'] == dolphin.crypto_implementations()
    assert set(report['acceleration']) == {'aes', 'sha1', 'sha1_many'}


def test_native_acceleration_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Leave out acceleration for an extension that cannot be imported.'''
    def probe(name: str) -> ModuleType:
        raise ImportError(name)

    monkeypatch.setattr(native, 'import_module', probe)
    report = native.native_features()['dolphin']
    assert not report['available']
    assert 'acceleration' not in report


def test_hashes() -> None:
    '''List every selectable hash name, independently of the configured hashes.'''
    expected = tuple(HASH_SELECTORS)
    assert feature_report(Config(version=0))['hashes'] == expected
    assert feature_report(Config(version=0, hashes=('md5',)))['hashes'] == expected
    assert 'sha3_512' in expected


@pytest.mark.usefixtures('missing_optional_hashes')
def test_hashes_missing_optional() -> None:
    '''Leave out hashes whose optional dependency is missing.'''
    assert feature_report(Config(version=0))['hashes'] == tuple(x for x in HASH_SELECTORS if x not in ('blake3', 'xxh3_64', 'xxh3_128'))


def _dat_report(options: dict[str, object]) -> object:
    config = Config.model_validate(options)
    manager = PluginManager()
    try:
        load_plugin_modules(config, manager)
        with manager.activate():
            return feature_report(config)['dat']
    finally:
        manager.shutdown()


@pytest.mark.parametrize('source', ('unset', 'missing', 'file', 'directory'))
def test_dat_status(tmp_path: Path, source: str) -> None:
    '''Report source configuration independently of local database copies and API credentials.'''
    dats = tmp_path / 'dats'
    libretro = tmp_path / 'libretro'
    ra = tmp_path / 'ra'
    (libretro / 'nested').mkdir(parents=True)
    (libretro / 'ignore.rdb').mkdir()
    (ra / '1').mkdir(parents=True)
    (ra / 'named').mkdir()
    (ra / 'named' / 'index.json').touch()
    databases: dict[str, dict[str, object]] = {
        'libretro': {'discover_paths': [str(libretro)]},
        'retroachievements': {'discover_paths': [str(ra)]},
    }
    options: dict[str, object] = {'version': 0, 'state-dir': str(tmp_path / 'state'), 'plugins': {'frit.core.dat.databases': databases}}
    if source != 'unset':
        options['dats'] = dats
    if source == 'file':
        dats.touch()
    if source == 'directory':
        dats.mkdir()

    assert _dat_report(options) == {
        'default_source_configured': source != 'unset',
        'default_source_available': source in ('file', 'directory'),
        'libretro_local': False,
        'remote_supported': True,
        'retroachievements_local': False,
        'retroachievements_web_api': False,
    }

    (libretro / 'nested' / 'system.RDB').touch()
    (ra / '1' / 'index.json').touch()
    databases['retroachievements']['api_key'] = _CREDENTIAL
    report = cast('dict[str, bool]', _dat_report(options))
    assert report['libretro_local']
    assert report['retroachievements_local']
    assert report['retroachievements_web_api']


def test_dat_status_without_databases(tmp_path: Path) -> None:
    '''Disabled database plugins, and databases whose state cannot be read, MUST be reported as unavailable.'''
    report = cast('dict[str, bool]', _dat_report({'version': 0, 'plugins': {'frit.core.dat.databases': {
        'libretro': {'state_dir': None}, 'retroachievements': False,
    }}}))
    assert not report['libretro_local']
    assert not report['retroachievements_local']
    assert not report['retroachievements_web_api']


def test_plugin_requirements(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Include requirements from initialized plugins without exposing their configuration values.'''
    mod = ModuleType('frit_test_feature_plugin')
    vars(mod).update(
        FRIT_PLUGIN_API_VERSION=PLUGIN_API_VERSION,
        FRIT_PLUGIN_MODULE_NAME='Test features',
        FRIT_PLUGIN_VERSION='test-version',
        FRIT_PLUGINS={'feature': _Plugin, 'disabled': _Plugin},
    )
    monkeypatch.setitem(sys.modules, mod.__name__, mod)
    manager = PluginManager()
    try:
        manager.load_plugin_module(mod.__name__, {'feature': {'endpoint': None}}, ('disabled',))
        with manager.activate():
            report = feature_report(Config(version=0))
        assert report['plugins'][mod.__name__] == {'feature': {
            'name': 'Feature test',
            'state': 'unloaded',
            'config_requirements': {
                'endpoint': {'description': 'Remote lookup.', 'specified': True},
                'token': {'description': 'Authentication.', 'specified': False},
            },
        }}
        manager.unload_plugin(mod.__name__, 'feature')
        with manager.activate():
            assert mod.__name__ not in feature_report(Config(version=0))['plugins']
    finally:
        manager.shutdown()
