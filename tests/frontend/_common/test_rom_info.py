# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for ROM reports built from the cache.'''

import sqlite3

from contextlib import closing, nullcontext
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
lazy import hashlib

lazy from io import BytesIO

import pytest

from frit.config.model import CacheConfig
from frit.core.plugin import PluginInfo, PluginState
from frit.core.registry import FORMAT_REGISTRY
from frit.frontend._common import rom_environment as rom_environment_module, rom_info as rom_info_module
from frit.frontend._common.rom_cache import LoadSettings, close_rom_caches, open_rom_cache
from frit.frontend._common.rom_info import rom_info
lazy from frit.core.formats.fallback.disc import GenericCHD
lazy from frit.core.rom import hash as hash_module
lazy from frit.core.rom.cache import HashValue
lazy from frit.core.rom.hash import get_verify_recorded_hashes, set_verify_recorded_hashes
lazy from frit.core.rom.optical.chd.dvd import write_dvd_chd
lazy from frit.core.util import read_shared_bytes

if TYPE_CHECKING:
    from collections.abc import Iterator
    from contextlib import AbstractContextManager
    from pathlib import Path
    from typing import Self

    from frit.core.rom.base import ROM
    from frit.core.types.info import SafeInfoProp
    from frit.frontend._common.rom_cache import CachedROM


class Reports:
    '''Makes reports of one ROM through a cache, counting how often the ROM is loaded.'''
    __slots__ = ('config', 'format', 'loads', 'path')

    def __init__(self: Self, directory: Path) -> None:
        self.config = CacheConfig.model_validate({'path': directory / 'cache', 'rom': {'min-hash-size': 0}})
        self.path = directory / 'source'
        self.format = 'unknown-raw'
        self.loads = 0

    def __call__(self: Self, *hashes: str, skip: bool = False) -> SafeInfoProp:
        def load(_cached: CachedROM, fmt: str | None) -> AbstractContextManager[ROM]:
            assert fmt in (None, FORMAT_REGISTRY[self.format].META.id)
            self.loads += 1
            return nullcontext(FORMAT_REGISTRY[self.format](self.path))

        settings = LoadSettings(path=self.path, format=self.format)
        cache = open_rom_cache(self.config)
        report = rom_info(cache, settings, load, hashes=None if skip else hashes)
        if cache is not None:
            cache.flush()
        return report

    def direct(self: Self, *hashes: str, skip: bool = False) -> SafeInfoProp:
        '''Return the report without the cache.'''
        rom = FORMAT_REGISTRY[self.format](self.path)
        return rom.serializable_info_without_hashes() if skip else rom.serializable_info_with_hashes(hashes)


@pytest.fixture
def reports(tmp_path: Path) -> Iterator[Reports]:
    rom_environment_module._clear()
    result = Reports(tmp_path)
    result.path.write_bytes(b'raw data')
    yield result
    close_rom_caches()
    rom_environment_module._clear()


def test_reuses_metadata_and_hashes(reports: Reports) -> None:
    '''The ROM MUST only be loaded for hashes that are missing, and reports MUST be the same as without the cache.'''
    assert reports('crc32', 'lr_crc') == reports.direct('crc32', 'lr_crc')
    assert reports('crc32') == reports.direct('crc32')
    assert reports(skip=True) == reports.direct(skip=True)
    assert reports.loads == 1

    for _ in range(2):
        # The order matters as well, as it is that of the output.
        assert repr(reports('crc32', 'sha1')) == repr(reports.direct('crc32', 'sha1'))
    assert reports('sha1', 'lr_crc') == reports.direct('sha1', 'lr_crc')
    assert reports.loads == 2


def test_reuses_derived_id(reports: Reports) -> None:
    '''The derived libretro ID MUST be known without loading the ROM again if it is the same as the libretro ID.'''
    assert reports('lr_crc') == reports.direct('lr_crc')
    report = reports('libretro_derived_id')
    assert report == reports.direct('libretro_derived_id')
    assert repr(reports('lr_crc', 'libretro_derived_id')) == repr(reports.direct('lr_crc', 'libretro_derived_id'))
    assert reports.loads == 1
    assert isinstance(report, dict)
    hashes = report['hashes']
    assert isinstance(hashes, dict)
    assert hashes['libretro_crc'] == 'Skipped'
    assert str(hashes['libretro_derived_id']).endswith('|crc')


def test_report_without_hashes(reports: Reports) -> None:
    '''A report made without hashes MUST be used for others without hashes, and MUST be replaced by one with hashes.'''
    for _ in range(2):
        assert reports(skip=True) == reports.direct(skip=True)
    assert reports.loads == 1
    for _ in range(2):
        assert reports('crc32') == reports.direct('crc32')
    assert reports.loads == 2
    assert reports(skip=True) == reports.direct(skip=True)
    assert reports() == reports.direct()
    assert reports.loads == 2


@pytest.mark.parametrize('hashes', ((), ('crc32',)))
def test_unknown_views_with_known_hashes(hashes: tuple[str, ...], reports: Reports) -> None:
    '''A report made without hashes MUST NOT be used for one with hashes, even if all of those are already cached.'''
    reports('crc32')
    close_rom_caches()
    with closing(sqlite3.connect(reports.config.rom_path)) as db, db:
        db.execute('DELETE FROM metadata')

    reports(skip=True)
    assert reports.loads == 2
    for _ in range(2):
        assert reports(*hashes) == reports.direct(*hashes)
        assert reports.loads == 3


def _make_arcade_set(reports: Reports) -> None:
    reports.path.unlink()
    reports.path.mkdir()
    for name in ('homebrew-p1.p1', '100-m1.m1', '100-c1.c1', '100-c2.c2', 'sm1.sm1'):
        (reports.path / name).write_bytes(name.encode())
    reports.format = 'arcade'


@pytest.mark.parametrize('hashes', ((), ('ra_hash',)))
def test_sections_without_applicable_hashes(hashes: tuple[str, ...], reports: Reports) -> None:
    '''A section that is empty because no selected hash applies to it MUST NOT count as one made without hashes.'''
    _make_arcade_set(reports)
    for _ in range(2):
        assert reports(*hashes) == reports.direct(*hashes)
    assert reports.loads == 1


def test_arcade_set(reports: Reports) -> None:
    '''Hashes in other places of a report MUST be cached too.'''
    _make_arcade_set(reports)
    for _ in range(2):
        assert repr(reports('crc32', 'sha1', 'ra_hash')) == repr(reports.direct('crc32', 'sha1', 'ra_hash'))
    assert reports('sha1') == reports.direct('sha1')
    assert reports.loads == 1
    assert reports('md5') == reports.direct('md5')
    assert reports.loads == 2


def test_chd_is_not_read_again(reports: Reports, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The checksums of a CHD file and the hashes of its tracks MUST be known, even if its metadata is gone.'''
    data = b'ABCD' * 2048
    with reports.path.open('w+b') as output:
        write_dvd_chd(output, BytesIO(data), logical_bytes=len(data), codecs=('zlib',))
    reports.format = GenericCHD.META.id
    expected = reports.direct('crc32', 'sha1')
    assert reports('crc32', 'sha1') == expected

    def fail(*_args: object, **_kwargs: object) -> None:
        pytest.fail('The disc was read')

    monkeypatch.setattr(hash_module, '_update_hashes', fail)
    assert reports('crc32', 'sha1') == expected
    assert reports.loads == 1
    close_rom_caches()
    with closing(sqlite3.connect(reports.config.rom_path)) as db, db:
        db.execute('DELETE FROM metadata')
    assert reports('crc32', 'sha1') == expected
    assert reports.loads == 2


def test_small_views_are_computed_again(reports: Reports) -> None:
    '''Hashes below the cutoff MUST be computed again, with the same report.'''
    reports.config = CacheConfig(path=reports.config.path)
    for _ in range(2):
        assert reports('crc32') == reports.direct('crc32')
    assert reports.loads == 2
    reports(skip=True)
    assert reports.loads == 2


def test_verify_recorded_hashes(reports: Reports) -> None:
    '''A changed setting for verifying recorded hashes MUST be a miss in the same process, and restoring it a hit.'''
    previous = get_verify_recorded_hashes()
    try:
        for verify, loads in ((False, 1), (False, 1), (True, 2), (True, 2), (False, 2)):
            set_verify_recorded_hashes(verify)
            reports('crc32')
            assert reports.loads == loads
    finally:
        set_verify_recorded_hashes(previous)


def test_without_cache(reports: Reports) -> None:
    reports.config = CacheConfig.model_validate({'path': reports.config.path, 'rom-info': {'disk-entries': 0}})
    for _ in range(2):
        assert reports('crc32') == reports.direct('crc32')
    assert reports.loads == 2
    assert not reports.config.path.exists()


def test_report_with_other_hashes_value(reports: Reports, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A report whose `hashes` are not a mapping MUST be returned without being stored.'''
    report = {'name': 'Game', 'hashes': ['unusual']}
    monkeypatch.setattr(FORMAT_REGISTRY['unknown-raw'], 'serializable_info_with_hashes', lambda *_args: report)
    for loads in (1, 2):
        assert reports('crc32') == report
        assert reports.loads == loads


#: The hashes and template of a report with two streams.
_VALUES: Any = {
    ('rom', 'crc32'): '1', ('rom', 'sha1'): None, ('rom', 'libretro_crc'): None, ('rom/components/a', 'crc32'): '2',
    ('container/b', 'md5'): '3', ('parts/0/rom', 'crc32'): '4',
}
_TEMPLATE: Any = {'hashes': {'components': {'a': None}, 'container': {'b': None}}, 'parts': [{'hashes': None}, 1]}


def _render(selected: tuple[str, ...], without: tuple[str, str] | None = None) -> object:
    hashes = {
        key: HashValue(view=key[0], algorithm=key[1], value=value, size=1, valid=True if key[0] == 'container/b' else None)
        for key, value in _VALUES.items() if key != without
    }
    return rom_info_module._render_report(_TEMPLATE, hashes, frozenset(selected))


def test_render_unknown_views() -> None:
    '''A report made without hashes MUST NOT be used for one with hashes, even if none are selected.'''
    with pytest.raises(rom_info_module._Missing):
        rom_info_module._render_report({'hashes': {}}, {}, frozenset())


def test_render_report() -> None:
    '''Hashes that do not apply MUST be left out, and identifiers that are not selected MUST be shown as skipped.'''
    container = {'b': {'type': 'md5', 'value': '3', 'valid': True}}
    assert _render(('crc32',)) == {
        'hashes': {
            'crc32': '1', 'retroachievements_hash': 'Skipped', 'libretro_crc': 'Skipped', 'libretro_derived_id': 'Skipped',
            'components': {'a': {'crc32': '2'}}, 'container': container,
        },
        'parts': [{'hashes': {'crc32': '4'}}, 1],
    }
    assert _render(('libretro_crc',)) == {
        'hashes': {
            'retroachievements_hash': 'Skipped', 'libretro_derived_id': 'Skipped', 'components': {'a': {}}, 'container': container,
        },
        'parts': [{'hashes': {}}, 1],
    }


@pytest.mark.parametrize(('selected', 'without'), (
    (('crc32',), ('rom', 'crc32')),
    (('crc32',), ('rom/components/a', 'crc32')),
    (('crc32',), ('parts/0/rom', 'crc32')),
    (('libretro_crc',), ('rom', 'libretro_crc')),
    ((), ('container/b', 'md5')),
    (('sha1',), None),
))
def test_render_missing_hash(selected: tuple[str, ...], without: tuple[str, str] | None) -> None:
    '''A report MUST NOT be built if any of its views lacks a selected hash.'''
    with pytest.raises(rom_info_module._Missing):
        _render(selected, without)


class _FakePlugin:
    __slots__ = ('config', 'plugin_provides_rom_formats')

    def __init__(self: Self, config: object) -> None:
        self.config = config
        self.plugin_provides_rom_formats = True


class _FakeManager:
    '''Plugin manager with one loaded plugin, whose configuration can be replaced as if the plugin was reloaded.'''
    __slots__ = ('__weakref__', 'generation', 'plugin')

    def __init__(self: Self) -> None:
        self.generation = 0
        self.plugin = _FakePlugin(None)

    def reload(self: Self, config: object) -> None:
        self.generation += 1
        self.plugin = _FakePlugin(config)

    def modules(self: Self) -> tuple[SimpleNamespace, ...]:
        return (SimpleNamespace(module='mod.test', version='1.0.0'),)

    def plugins(self: Self) -> tuple[PluginInfo, ...]:
        config = cast('Any', self.plugin.config)
        return (PluginInfo(module='mod.test', plugin_id='test', name='Test', state=PluginState.LOADED, config=config),)

    def loaded_plugin(self: Self, module: str, plugin_id: str) -> _FakePlugin:
        return self.plugin


def test_hidden_plugin_config(monkeypatch: pytest.MonkeyPatch, reports: Reports) -> None:
    '''A change to a hidden field inside a mapping and sequence, such as a key, MUST be a miss, and MUST NOT be stored.'''
    @dataclass(kw_only=True, frozen=True, slots=True)
    class _KeyConfig:
        key: bytes = field(repr=False)

    @dataclass(kw_only=True, frozen=True, slots=True)
    class _PluginConfig:
        settings: frozendict[int | str, tuple[_KeyConfig, ...]]

    manager = _FakeManager()
    monkeypatch.setattr(rom_environment_module, 'active_plugin_manager', lambda: manager)
    values = (b'synthetic-first-value', b'synthetic-second-value')
    configs = (
        _PluginConfig(settings=frozendict({1: (_KeyConfig(key=values[0]),), 'empty': ()})),
        _PluginConfig(settings=frozendict({'empty': (), 1: (_KeyConfig(key=values[0]),)})),
        _PluginConfig(settings=frozendict({1: (_KeyConfig(key=values[1]),), 'empty': ()})),
    )
    assert repr(configs[0]) == repr(configs[2])
    signatures = []
    for config, loads in zip(configs, (1, 1, 2), strict=True):
        manager.reload(config)
        environment = rom_environment_module.current_environment()
        signatures.append((environment.selection_signature, environment.content_signature))
        for _ in range(2):
            reports('crc32')
            assert reports.loads == loads
    assert signatures[0] == signatures[1]
    assert set(signatures[0]).isdisjoint(signatures[2])

    close_rom_caches()
    database = read_shared_bytes(reports.config.rom_path)
    for value in values:
        assert value not in database
        assert hashlib.sha256(value).hexdigest().encode() not in database
