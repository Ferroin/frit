# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for shared frontend ROM info caching helpers.'''

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Never
lazy from dataclasses import dataclass, field

lazy import pytest

from frit.config.model import CacheConfig
from frit.core.plugin import PluginInfo, PluginRef, PluginState, ROMInfoCacheAction
from frit.core.rom.infocache import ROMInfoEntry
from frit.core.version import VERSION
from frit.frontend._common import rom_info as rom_info_module
lazy from frit.core.util import read_shared_bytes


class _FakePlugin:
    __slots__ = ('plugin_provides_rom_formats', 'plugin_provides_patch_formats',
                 'plugin_provides_container_formats', 'plugin_provides_naming_formats', '_action')

    def __init__(self: '_FakePlugin', *, provides_rom: bool = False, action: ROMInfoCacheAction = ROMInfoCacheAction.KEEP) -> None:
        self.plugin_provides_rom_formats = provides_rom
        self.plugin_provides_patch_formats = False
        self.plugin_provides_container_formats = False
        self.plugin_provides_naming_formats = False
        self._action = action

    def rom_info_cache_action(self: '_FakePlugin', format_id: str, old_version: str, new_version: str) -> ROMInfoCacheAction:
        return self._action


def test_snapshot_follows_dependencies_and_skips_unloaded(monkeypatch: pytest.MonkeyPatch) -> None:
    '''_snapshot MUST follow plugin dependencies, skip already-visited/missing entries, and skip None loaded plugins.'''
    dep_ref = PluginRef(module='mod.dep', plugin_id='dep')
    missing_ref = PluginRef(module='mod.missing', plugin_id='missing')
    config = SimpleNamespace(setting='first')
    main_info = PluginInfo(
        module='mod.main', plugin_id='main', name='Main', state=PluginState.LOADED, config=config, requires=(dep_ref, missing_ref),
    )
    dep_info = PluginInfo(
        module='mod.dep', plugin_id='dep', name='Dep', state=PluginState.LOADED, config=None, requires=(),
    )
    gone_info = PluginInfo(
        module='mod.gone', plugin_id='gone', name='Gone', state=PluginState.LOADED, config=None, requires=(),
    )
    main_plugin = _FakePlugin(provides_rom=True)
    dep_plugin = _FakePlugin(provides_rom=False)

    class _FakeManager:
        __slots__ = ()

        def modules(self: '_FakeManager') -> tuple[SimpleNamespace, ...]:
            return (
                SimpleNamespace(module='mod.main', version='1.0.0'),
                SimpleNamespace(module='mod.dep', version='1.0.0'),
                SimpleNamespace(module='mod.gone', version='1.0.0'),
            )

        def plugins(self: '_FakeManager') -> tuple[PluginInfo, ...]:
            return (main_info, dep_info, gone_info)

        def loaded_plugin(self: '_FakeManager', module: str, plugin_id: str) -> Any:
            if (module, plugin_id) == ('mod.main', 'main'):
                return main_plugin
            if (module, plugin_id) == ('mod.dep', 'dep'):
                return dep_plugin
            return None

    monkeypatch.setattr(rom_info_module, 'active_plugin_manager', lambda: _FakeManager())

    signature, versions, plugins = rom_info_module._snapshot()
    assert set(versions) == {'mod.main:main', 'mod.dep:dep'}
    assert set(plugins) == {'mod.main:main', 'mod.dep:dep'}

    config.setting = 'second'
    assert rom_info_module._snapshot()[0] != signature


def test_rom_info_invalidates_cache_when_hidden_plugin_config_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    '''A change to a hidden field inside a mapping and sequence MUST invalidate the cached report.'''
    @dataclass(kw_only=True, frozen=True, slots=True)
    class _KeyConfig:
        key: bytes = field(repr=False)

    @dataclass(kw_only=True, frozen=True, slots=True)
    class _PluginConfig:
        settings: frozendict[int | str, tuple[_KeyConfig, ...]]

    plugin = _FakePlugin(provides_rom=True)

    def _plugin_info() -> tuple[PluginInfo, ...]:
        return (PluginInfo(module='mod.test', plugin_id='test', name='Test', state=PluginState.LOADED, config=plugin_config),)

    manager = SimpleNamespace(
        modules=lambda: (SimpleNamespace(module='mod.test', version='1.0.0'),),
        plugins=_plugin_info,
        loaded_plugin=lambda module, plugin_id: plugin,
    )
    monkeypatch.setattr(rom_info_module, 'active_plugin_manager', lambda: manager)

    rom_path = tmp_path / 'sample.bin'
    rom_path.write_bytes(b'1234')
    cache_config = CacheConfig.model_validate({'directory': tmp_path / 'cache', 'rom_info': {'compression': 'never'}})
    loads = 0

    @contextmanager
    def _load() -> Iterator[Any]:
        nonlocal loads
        loads += 1
        report = {'load': loads, 'hashes': {}}
        yield SimpleNamespace(
            META=SimpleNamespace(id='raw'), primary_path=rom_path, secondary_paths=(), auxiliary_paths=(),
            serializable_info_without_hashes=lambda: report,
        )

    first_value = b'synthetic-first-value'
    second_value = b'synthetic-second-value'
    plugin_config = _PluginConfig(settings=frozendict({1: (_KeyConfig(key=first_value),), 'empty': ()}))
    original_repr = repr(plugin_config)
    signature = rom_info_module._snapshot()[0]
    assert rom_info_module.rom_info(cache_config, rom_path, _load, options={}, hashes=None) == {'load': 1, 'hashes': {}}

    plugin_config = _PluginConfig(settings=frozendict({'empty': (), 1: (_KeyConfig(key=first_value),)}))
    assert rom_info_module._snapshot()[0] == signature
    assert rom_info_module.rom_info(cache_config, rom_path, _load, options={}, hashes=None) == {'load': 1, 'hashes': {}}

    plugin_config = _PluginConfig(settings=frozendict({1: (_KeyConfig(key=second_value),), 'empty': ()}))
    assert repr(plugin_config) == original_repr
    updated_signature = rom_info_module._snapshot()[0]
    assert updated_signature != signature
    assert rom_info_module.rom_info(cache_config, rom_path, _load, options={}, hashes=None) == {'load': 2, 'hashes': {}}
    assert rom_info_module.rom_info(cache_config, rom_path, _load, options={}, hashes=None) == {'load': 2, 'hashes': {}}

    database = read_shared_bytes(cache_config.rom_info_path)
    assert first_value not in signature.encode() and first_value not in database
    assert second_value not in updated_signature.encode() and second_value not in database


def test_config_value_handles_a_cycle_inside_a_dataclass() -> None:
    '''A self-referential configuration field can be fingerprinted consistently.'''
    @dataclass(kw_only=True, frozen=True, slots=True)
    class _Config:
        items: list[object]

    first: list[object] = []
    first.append(first)
    second: list[object] = []
    second.append(second)

    first_signature = rom_info_module._digest(rom_info_module._config_value(_Config(items=first), set()))
    second_signature = rom_info_module._digest(rom_info_module._config_value(_Config(items=second), set()))
    assert first_signature == second_signature


def test_config_value_distinguishes_dataclass_types() -> None:
    '''Dataclass types with identical field names and values have different fingerprints.'''
    @dataclass(kw_only=True, frozen=True, slots=True)
    class _First:
        pass

    @dataclass(kw_only=True, frozen=True, slots=True)
    class _Second:
        pass

    first_signature = rom_info_module._digest(rom_info_module._config_value(_First(), set()))
    second_signature = rom_info_module._digest(rom_info_module._config_value(_Second(), set()))
    assert first_signature != second_signature


def test_action_handles_mismatched_plugins_and_versions() -> None:
    '''_action MUST return REFRESH_ALL when plugin sets differ, cached version is >= current, or version is invalid.'''
    base = ROMInfoEntry(
        revision='1', version=VERSION, format_id='raw', plugins={'m:p': '1.0.0'},
        dependencies=(), required=(), report={}, selected=None, hashes={}, bindings=(),
    )
    plugin_map: dict[str, Any] = {'m:p': (_FakePlugin(), ('raw',))}

    # Mismatched plugin keys
    other_map: dict[str, Any] = {'m:other': (_FakePlugin(), ('raw',))}
    assert rom_info_module._action(base, {'m:other': '1.0.0'}, other_map) is ROMInfoCacheAction.REFRESH_ALL

    # Cached version newer than current VERSION
    newer = ROMInfoEntry(
        revision='1', version='999.0.0', format_id='raw', plugins={'m:p': '1.0.0'},
        dependencies=(), required=(), report={}, selected=None, hashes={}, bindings=(),
    )
    assert rom_info_module._action(newer, {'m:p': '1.0.0'}, plugin_map) is ROMInfoCacheAction.REFRESH_ALL

    # Non-numeric version string
    invalid = ROMInfoEntry(
        revision='1', version='not-a-version', format_id='raw', plugins={'m:p': '1.0.0'},
        dependencies=(), required=(), report={}, selected=None, hashes={}, bindings=(),
    )
    assert rom_info_module._action(invalid, {'m:p': '1.0.0'}, plugin_map) is ROMInfoCacheAction.REFRESH_ALL


def test_hash_section_omits_missing_selected_hash() -> None:
    '''_hash_section MUST omit a selected algorithm when its value is not present in cached hashes.'''
    result = rom_info_module._hash_section(
        {'components': {}, 'container': None},
        ('hashes',),
        {},
        frozenset({'crc32'}),
        extract=False,
    )
    assert 'crc32' not in result


def test_rom_info_drops_cached_entry_when_format_id_changes(tmp_path: Path) -> None:
    '''rom_info MUST discard prior cached hashes when the loaded ROM has a different format_id.'''
    rom_path = tmp_path / 'sample.bin'
    rom_path.write_bytes(b'1234')
    config = CacheConfig.model_validate({'directory': tmp_path / 'cache'})

    class _FakeROM:
        __slots__ = ('META', 'primary_path', 'secondary_paths', 'auxiliary_paths', '_hash')

        def __init__(self: '_FakeROM', format_id: str, hash_val: str) -> None:
            self.META = SimpleNamespace(id=format_id)
            self.primary_path = rom_path
            self.secondary_paths = ()
            self.auxiliary_paths = ()
            self._hash = hash_val

        def serializable_info_without_hashes(self: '_FakeROM') -> dict[str, Any]:
            return {'format': self.META.id, 'hashes': {}}

        def serializable_info_with_hashes(self: '_FakeROM', selected: tuple[str, ...]) -> dict[str, Any]:
            return {'format': self.META.id, 'hashes': {name: self._hash for name in selected}}

    @contextmanager
    def _load(format_id: str, hash_val: str) -> Iterator[Any]:
        yield _FakeROM(format_id, hash_val)

    first = rom_info_module.rom_info(config, rom_path, lambda: _load('fmt_a', 'aaaa'), options={}, hashes=('crc32',))
    assert first == {'format': 'fmt_a', 'hashes': {'crc32': 'aaaa'}}

    # Requesting an additional hash triggers a load; changing format_id must discard fmt_a's cached crc32.
    second = rom_info_module.rom_info(config, rom_path, lambda: _load('fmt_b', 'bbbb'), options={}, hashes=('crc32', 'sha1'))
    assert second == {'format': 'fmt_b', 'hashes': {'crc32': 'bbbb', 'sha1': 'bbbb'}}


def test_cache_raw_fallback(tmp_path: Path) -> None:
    '''The effective raw fallback option MUST distinguish otherwise identical keys.'''
    from contextlib import nullcontext

    from frit.core.formats.fallback.raw import UnknownRaw

    path = tmp_path / 'source'
    path.write_bytes(b'raw data')
    config = CacheConfig(path=tmp_path / 'cache')

    def fail() -> Never:
        raise ValueError('loader used')

    result = rom_info_module.rom_info(config, path, lambda: nullcontext(UnknownRaw(path)), options=(), hashes=None, raw_fallback=True)
    assert rom_info_module.rom_info(config, path, fail, options=(), hashes=None, raw_fallback=True) == result
    with pytest.raises(ValueError, match='loader used'):
        rom_info_module.rom_info(config, path, fail, options=(), hashes=None, raw_fallback=False)
