# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared ROM report caching for frontends.'''

import logging

from typing import TYPE_CHECKING
lazy import sqlite3

from frit.core.rom.hash import HASH_SELECTORS
lazy from frit.core.plugin import ROMInfoCacheAction
lazy from frit.core.rom.flat import FlatROM
lazy from frit.core.rom.hash import SKIPPED, get_verify_recorded_hashes, normalize_hash_names
lazy from frit.core.rom.infocache import ROMInfoCache, ROMInfoEntry, canonical_rom_info_path
lazy from frit.core.util import record_path_dependency, track_path_dependencies
lazy from frit.core.version import VERSION

lazy from .rom_environment import _action, _digest, current_environment

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from contextlib import AbstractContextManager
    from pathlib import Path
    from typing import Final

    from frit.config.model import CacheConfig
    from frit.core.rom.base import ROM
    from frit.core.rom.infocache import CachedHashes, HashLocation
    from frit.core.types.info import SafeInfoProp

_LOGGER: Final = logging.getLogger(__name__)
_ALGORITHMS: Final = tuple(HASH_SELECTORS.values())
_IDENTIFIERS: Final = ('retroachievements_hash', 'libretro_crc')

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
    # Whether recorded hashes are verified changes the hashes reported for the same ROM.
    options = (options, raw_fallback, get_verify_recorded_hashes())
    environment = current_environment()
    cache = ROMInfoCache(
        config.rom_info_path, max_entries=config.rom_info.disk_entries, compression=config.rom_info.compression,
    )
    try:
        paths = tuple(str(canonical_rom_info_path(path)) for path in required)
        # The supplied spelling can affect report fields and format detection.
        key = _digest((str(source), tuple(map(str, patches)), paths, options, environment.selection_signature))
        lookup = cache.lookup(key)
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        _LOGGER.debug('Cannot read ROM info cache: %s', error)
        lookup = None
    previous, entry = (None, None) if lookup is None else lookup
    action = ROMInfoCacheAction.REFRESH_ALL if entry is None else _action(entry, environment)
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
            post_environment = current_environment()
            post_key = _digest((str(source), tuple(map(str, patches)), paths, options, post_environment.selection_signature))
            cache.put(
                post_key, required[0], ROMInfoEntry(
                    revision='', version=VERSION, format_id=format_id, plugins=dict(post_environment.versions), dependencies=tuple(observed),
                    required=required, report=template, selected=names, hashes=prior_hashes, bindings=() if entry is None else entry.bindings,
                ), previous=previous if post_key == key else None,
            )
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            _LOGGER.debug('Cannot write ROM info cache: %s', error)

    if selected == missing:
        return report
    return _report_hashes(template, prior_hashes, frozenset(HASH_SELECTORS[name] for name in selected or ()), skip=selected is None)


__all__: Final = ('rom_info',)
