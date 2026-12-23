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
from frit.core.plugin import PluginInfo, PluginState
from frit.frontend._common import rom_environment as rom_environment_module, rom_info as rom_info_module
lazy from frit.core.rom.hash import get_verify_recorded_hashes, set_verify_recorded_hashes
lazy from frit.core.util import read_shared_bytes


class _FakePlugin:
    __slots__ = ('config', 'plugin_provides_rom_formats')

    def __init__(self: '_FakePlugin', config: object) -> None:
        self.config = config
        self.plugin_provides_rom_formats = True


class _FakeManager:
    '''Plugin manager with one loaded plugin, whose configuration can be replaced as if the plugin was reloaded.'''
    __slots__ = ('generation', 'plugin', '__weakref__')

    def __init__(self: '_FakeManager') -> None:
        self.generation = 0
        self.plugin = _FakePlugin(None)

    def reload(self: '_FakeManager', config: object) -> None:
        self.generation += 1
        self.plugin = _FakePlugin(config)

    def modules(self: '_FakeManager') -> tuple[SimpleNamespace, ...]:
        return (SimpleNamespace(module='mod.test', version='1.0.0'),)

    def plugins(self: '_FakeManager') -> tuple[PluginInfo, ...]:
        return (PluginInfo(module='mod.test', plugin_id='test', name='Test', state=PluginState.LOADED, config=self.plugin.config),)

    def loaded_plugin(self: '_FakeManager', module: str, plugin_id: str) -> _FakePlugin:
        return self.plugin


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

    manager = _FakeManager()
    monkeypatch.setattr(rom_environment_module, 'active_plugin_manager', lambda: manager)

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
    manager.reload(plugin_config)
    signature = rom_environment_module.current_environment().selection_signature
    assert rom_info_module.rom_info(cache_config, rom_path, _load, options={}, hashes=None) == {'load': 1, 'hashes': {}}

    plugin_config = _PluginConfig(settings=frozendict({'empty': (), 1: (_KeyConfig(key=first_value),)}))
    manager.reload(plugin_config)
    assert rom_environment_module.current_environment().selection_signature == signature
    assert rom_info_module.rom_info(cache_config, rom_path, _load, options={}, hashes=None) == {'load': 1, 'hashes': {}}

    plugin_config = _PluginConfig(settings=frozendict({1: (_KeyConfig(key=second_value),), 'empty': ()}))
    assert repr(plugin_config) == original_repr
    manager.reload(plugin_config)
    updated_signature = rom_environment_module.current_environment().selection_signature
    assert updated_signature != signature
    assert rom_info_module.rom_info(cache_config, rom_path, _load, options={}, hashes=None) == {'load': 2, 'hashes': {}}
    assert rom_info_module.rom_info(cache_config, rom_path, _load, options={}, hashes=None) == {'load': 2, 'hashes': {}}

    database = read_shared_bytes(cache_config.rom_info_path)
    assert first_value not in signature.encode() and first_value not in database
    assert second_value not in updated_signature.encode() and second_value not in database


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


def test_cache_verify_recorded_hashes(tmp_path: Path) -> None:
    '''A changed setting for verifying recorded hashes MUST be a miss in the same process, and restoring it a hit.'''
    from contextlib import nullcontext

    from frit.core.formats.fallback.raw import UnknownRaw

    path = tmp_path / 'source'
    path.write_bytes(b'raw data')
    config = CacheConfig(path=tmp_path / 'cache')
    previous = get_verify_recorded_hashes()
    loads = []

    def load() -> nullcontext[UnknownRaw]:
        loads.append(get_verify_recorded_hashes())
        return nullcontext(UnknownRaw(path))

    try:
        for verify in (False, False, True, True, False):
            set_verify_recorded_hashes(verify)
            rom_info_module.rom_info(config, path, load, options=(), hashes=('crc32',))
    finally:
        set_verify_recorded_hashes(previous)

    assert loads == [False, True]
