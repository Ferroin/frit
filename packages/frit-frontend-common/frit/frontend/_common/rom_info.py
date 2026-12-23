# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared ROM report caching for frontends.'''

import logging

from typing import TYPE_CHECKING
lazy import json
lazy import sqlite3

lazy from collections.abc import Mapping, Sequence
lazy from dataclasses import fields, is_dataclass
lazy from hashlib import sha256

from frit.core.rom.hash import HASH_SELECTORS
lazy from frit.core.file.expansion import get_max_expanded_size
lazy from frit.core.file.naming import REGISTRY as NAME_REGISTRY
lazy from frit.core.plugin import PluginState, ROMInfoCacheAction, active_plugin_manager
lazy from frit.core.registry import CONTAINER_REGISTRY, FORMAT_REGISTRY, PATCH_REGISTRY
lazy from frit.core.rom.flat import FlatROM
lazy from frit.core.rom.hash import SKIPPED, get_verify_recorded_hashes, normalize_hash_names
lazy from frit.core.rom.infocache import ROMInfoCache, ROMInfoEntry, canonical_rom_info_path
lazy from frit.core.util import record_path_dependency, track_path_dependencies
lazy from frit.core.version import VERSION

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from contextlib import AbstractContextManager
    from pathlib import Path
    from typing import Final

    from frit.config.model import CacheConfig
    from frit.core.plugin import FritPlugin
    from frit.core.rom.base import ROM
    from frit.core.rom.infocache import CachedHashes, HashLocation
    from frit.core.types.info import SafeInfoProp

_LOGGER: Final = logging.getLogger(__name__)
_ALGORITHMS: Final = tuple(HASH_SELECTORS.values())
_IDENTIFIERS: Final = ('retroachievements_hash', 'libretro_crc')
# Increment when changes to core-owned report, detection, or hash semantics invalidate old reports.
# Revision 4 also invalidates reports whose signatures omitted hidden plugin configuration fields.
_REPORT_COMPATIBILITY: Final = 4


def _config_value(value: object, active: set[int]) -> object:
    '''Describe a configuration value for hashing, including dataclass fields hidden from repr.'''
    if value is None or isinstance(value, (str, int, float)):
        return value
    identity = id(value)
    if identity in active:
        return ('repr', repr(value))
    active.add(identity)
    try:
        if is_dataclass(value) and not isinstance(value, type):
            config_type = type(value)
            values = {field.name: _config_value(getattr(value, field.name), active) for field in fields(value)}
            return ('dataclass', config_type.__module__, config_type.__qualname__, values)
        if isinstance(value, Mapping):
            # Normalize and sort entries so non-string keys and mapping iteration order are both supported.
            entries = [(_config_value(key, active), _config_value(item, active)) for key, item in value.items()]
            return ('mapping', sorted(entries, key=lambda entry: json.dumps(entry, sort_keys=True)))
        if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray, memoryview)):
            return ('sequence', [_config_value(item, active) for item in value])
        return ('repr', repr(value))
    finally:
        active.remove(identity)


def _snapshot() -> tuple[str, dict[str, str], dict[str, tuple[FritPlugin, tuple[str, ...]]]]:
    '''Capture active formats, plugin configuration, and separately comparable plugin versions.'''
    registries = (FORMAT_REGISTRY, CONTAINER_REGISTRY, PATCH_REGISTRY, NAME_REGISTRY)
    for registry in registries:
        registry.init()

    formats = tuple(registry.detection_signature() for registry in registries)
    manager = active_plugin_manager()
    modules = {module.module: module.version for module in manager.modules()}
    versions = {}
    plugins = {}
    configs = {}
    loaded = {
        f'{info.module}:{info.plugin_id}': info for info in manager.plugins()
        if info.state is PluginState.LOADED
    }
    pending = list(loaded)
    dependencies = set()
    while pending:
        ident = pending.pop()
        if ident in plugins or ident not in loaded:
            continue
        info = loaded[ident]
        plugin = manager.loaded_plugin(info.module, info.plugin_id)
        if plugin is None:
            continue
        registrations = tuple(sorted({name for registry in registries for name in registry.registrations(plugin)}))
        if not registrations and ident not in dependencies and not (
            plugin.plugin_provides_rom_formats or plugin.plugin_provides_patch_formats
            or plugin.plugin_provides_container_formats or plugin.plugin_provides_naming_formats
        ):
            continue
        versions[ident] = modules[info.module]
        config = info.config
        configs[ident] = _config_value(config, set()) if is_dataclass(config) and not isinstance(config, type) else repr(config)
        plugins[ident] = (plugin, registrations)
        for ref in info.requires:
            dependency = str(ref)
            dependencies.add(dependency)
            pending.append(dependency)
    signature = _digest((formats, configs, get_max_expanded_size(), get_verify_recorded_hashes()))
    return signature, versions, plugins


def _digest(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def _action(
    entry: ROMInfoEntry, versions: dict[str, str], plugins: dict[str, tuple[FritPlugin, tuple[str, ...]]],
) -> ROMInfoCacheAction:
    if entry.plugins.keys() != versions.keys():
        return ROMInfoCacheAction.REFRESH_ALL
    if entry.version != VERSION:
        try:
            if tuple(map(int, entry.version.split('.'))) >= tuple(map(int, VERSION.split('.'))):
                return ROMInfoCacheAction.REFRESH_ALL
        except ValueError:
            return ROMInfoCacheAction.REFRESH_ALL
    result = ROMInfoCacheAction.KEEP
    for ident, version in versions.items():
        previous = entry.plugins[ident]
        if version == previous:
            continue
        plugin, formats = plugins[ident]
        relevant = (entry.format_id,) if entry.format_id in formats else formats
        for format_id in relevant or (entry.format_id,):
            action = plugin.rom_info_cache_action(format_id, previous, version)
            if action is ROMInfoCacheAction.REFRESH_ALL:
                return action
            if action is ROMInfoCacheAction.REFRESH_METADATA:
                result = action
    return result


def _hash_section(
    section: dict[str | int, SafeInfoProp], location: HashLocation, hashes: CachedHashes,
    selected: frozenset[str], *, extract: bool,
) -> dict[str | int, SafeInfoProp]:
    '''Extract or render the selected hash values, keeping component structure and checksums.'''
    result: dict[str | int, SafeInfoProp] = {}
    standard_section = 'components' in section and 'container' in section
    for algorithm in _ALGORITHMS:
        if extract:
            value = section.get(algorithm)
            if algorithm in selected and isinstance(value, str):
                hashes[location, algorithm] = value
        elif algorithm in selected:
            if (value := hashes.get((location, algorithm))) is not None:
                result[algorithm] = value
        elif standard_section and algorithm in _IDENTIFIERS:
            result[algorithm] = SKIPPED
    for key, value in section.items():
        if key == 'components' and isinstance(value, dict):
            result[key] = {
                name: _hash_section(component, (*location, key, name), hashes, selected, extract=extract)
                for name, component in value.items() if isinstance(component, dict)
            }
        elif key not in _ALGORITHMS:
            result[key] = value
    return result


def _report_hashes(
    value: SafeInfoProp, hashes: CachedHashes, selected: frozenset[str], *,
    extract: bool = False, skip: bool = False, location: HashLocation = (),
) -> SafeInfoProp:
    if isinstance(value, list):
        return [
            _report_hashes(item, hashes, selected, extract=extract, skip=skip, location=(*location, index))
            for index, item in enumerate(value)
        ]
    if not isinstance(value, dict):
        return value
    return {
        key: ({} if skip else _hash_section(item, (*location, key), hashes, selected, extract=extract))
        if key == 'hashes' and isinstance(item, dict)
        else _report_hashes(item, hashes, selected, extract=extract, skip=skip, location=(*location, key))
        for key, item in value.items()
    }


def rom_info(
    config: CacheConfig, source: Path, load: Callable[[], AbstractContextManager[ROM]], *,
    options: object, hashes: Iterable[str] | None, patches: tuple[Path, ...] = (),
    cacheable: Callable[[], bool] | None = None, raw_fallback: bool = True,
) -> SafeInfoProp:
    '''Return the ROM report, reusing valid metadata and the hashes already computed.

       A None hash selection means the caller requested empty hash mappings.
       The effective `raw_fallback` setting is part of the cache key.
       The loader owns the ROM's lifetime and any frontend-specific errors.
    '''
    selected = None if hashes is None else normalize_hash_names(hashes)
    if config.rom_info.disk_entries == 0:
        with load() as rom:
            return rom.serializable_info_without_hashes() if selected is None else rom.serializable_info_with_hashes(selected)

    required = (source, *patches)
    options = (options, raw_fallback)
    signature, versions, plugins = _snapshot()
    cache = ROMInfoCache(
        config.rom_info_path, max_entries=config.rom_info.disk_entries, compression=config.rom_info.compression,
    )
    try:
        paths = tuple(str(canonical_rom_info_path(path)) for path in required)
        # The supplied spelling can affect report fields and format detection.
        key = _digest((str(source), tuple(map(str, patches)), paths, options, signature, _REPORT_COMPATIBILITY))
        lookup = cache.lookup(key)
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        _LOGGER.debug('Cannot read ROM info cache: %s', error)
        lookup = None
    previous, entry = (None, None) if lookup is None else lookup
    action = ROMInfoCacheAction.REFRESH_ALL if entry is None else _action(entry, versions, plugins)
    if action is ROMInfoCacheAction.REFRESH_ALL:
        entry = None
    if entry is not None and action is ROMInfoCacheAction.KEEP and (
        selected is None or (entry.selected is not None and set(selected).issubset(entry.selected))
    ):
        reported = frozenset(HASH_SELECTORS[name] for name in selected or ())
        return _report_hashes(entry.report, entry.hashes, reported, skip=selected is None)

    prior_names = None if entry is None else entry.selected
    prior_hashes = {} if entry is None else entry.hashes.copy()
    missing = None if selected is None and prior_names is None else tuple(
        name for name in selected or () if name not in (prior_names or ())
    )
    with track_path_dependencies() as observed:
        for path in required:
            record_path_dependency(path)
        with load() as rom:
            required = (*required, rom.primary_path, *rom.secondary_paths, *rom.auxiliary_paths)
            if isinstance(rom, FlatROM):
                required = (*required, *(patch.path for patch in rom.patches))
            for path in required:
                record_path_dependency(path)
            format_id = rom.META.id
            if entry is not None and entry.format_id != format_id:
                entry, prior_names, prior_hashes, missing = None, None, {}, selected
            report = rom.serializable_info_without_hashes() if missing is None else rom.serializable_info_with_hashes(missing)

    computed = frozenset(HASH_SELECTORS[name] for name in missing or ())
    template = _report_hashes(report, prior_hashes, computed, extract=True)
    names = None if missing is None else tuple(dict.fromkeys((*(prior_names or ()), *missing)))
    if entry is not None and prior_names is not None:
        observed.update(entry.dependencies)
    if lookup is not None and (cacheable is None or cacheable()):
        try:
            # Loading the ROM or computing its info may lazy-load format, patch, or naming plugins.
            # Store the entry under the post-load snapshot so subsequent lookups in the same process hit.
            post_signature, post_versions, _ = _snapshot()
            post_key = _digest((str(source), tuple(map(str, patches)), paths, options, post_signature, _REPORT_COMPATIBILITY))
            cache.put(
                post_key, required[0], ROMInfoEntry(
                    revision='', version=VERSION, format_id=format_id, plugins=post_versions, dependencies=tuple(observed),
                    required=required, report=template, selected=names, hashes=prior_hashes, bindings=() if entry is None else entry.bindings,
                ), previous=previous if post_key == key else None,
            )
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            _LOGGER.debug('Cannot write ROM info cache: %s', error)

    if selected == missing:
        return report
    return _report_hashes(template, prior_hashes, frozenset(HASH_SELECTORS[name] for name in selected or ()), skip=selected is None)


__all__: Final = ('rom_info',)
