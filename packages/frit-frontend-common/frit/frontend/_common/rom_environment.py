# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The environment that cached ROM information depends on: the active formats, and the plugins providing them.

   Working out the environment takes tens of milliseconds, so
   current_environment() keeps it for each plugin manager, and uses it
   again until something it depends on changes.'''

from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING, cast
from weakref import WeakKeyDictionary
lazy import json

lazy from collections.abc import Mapping, Sequence, Set
lazy from dataclasses import fields, is_dataclass
lazy from hashlib import sha256

lazy from frit.core.file.expansion import get_max_expanded_size
lazy from frit.core.file.naming import REGISTRY as NAME_REGISTRY
lazy from frit.core.plugin import FormatPlugin, PluginState, ROMInfoCacheAction, active_plugin_manager
lazy from frit.core.registry import CONTAINER_REGISTRY, FORMAT_REGISTRY, PATCH_REGISTRY
lazy from frit.core.rom.cache import RecordEnvironment, is_playlist
lazy from frit.core.version import VERSION

if TYPE_CHECKING:
    from collections.abc import Collection
    from typing import Any, Final

    from frit.core.plugin import FritPlugin, PluginManager
    from frit.core.rom.cache import RecordKind

# Increment when changes to core-owned report, detection, or hash semantics invalidate old reports.
# Revision 4 also invalidates reports whose signatures omitted hidden plugin configuration fields.
# Revision 5 finds archive members with names that start with a slash, have `..` components, or on Windows look like they
# start with a drive letter, and confines the references of files in archives to the archive.
# Revision 6 adds the derived libretro identifier.
# Revision 8 identifies the headerless FDS view by its named part.
_REPORT_COMPATIBILITY: Final = 8


@dataclass(kw_only=True, frozen=True, slots=True)
class Environment:
    '''What the results of loading a ROM depend on, other than the ROM and the options it is loaded with.

       Both signatures cover the plugins that provide ROM, container, or
       patch formats or filename parsers, the plugins those require, the
       configuration of all of them other than format priorities,
       preferred extensions, and conversion options, the
       expanded size limit, and the compatibility revision. They are
       digests, so they do not reveal decryption keys. Plugin versions are
       not part of them, so that they can be compared separately.'''
    selection_signature: str
    '''Signature for the choice of a format, archive member, and patches, which also covers the active ROM, container, and patch formats
       and their priorities.'''
    content_signature: str
    '''Signature for hashes and metadata of a ROM whose format is already known.'''
    versions: frozendict[str, str]
    '''The version of the module of each plugin, by `module:plugin_id`.'''
    plugins: frozendict[str, tuple[FritPlugin[Any], tuple[str, ...]]]
    '''Each plugin and the IDs of the formats it registered, by `module:plugin_id`.'''
    name_parsers: tuple[str, ...]
    '''The IDs of the active filename parsers in the order they are used, which is the order of their results in reports.'''


type _Counters = tuple[int | None, ...]
type _Configs = tuple[tuple[FritPlugin[Any], object], ...]


@dataclass(kw_only=True, frozen=True, slots=True)
class _Kept:
    '''An environment, and the state it is valid for.'''
    environment: Environment
    counters: _Counters
    configs: _Configs


_KEPT: Final[WeakKeyDictionary[PluginManager, _Kept]] = WeakKeyDictionary()
_KEPT_LOCK: Final = Lock()


def _config_value(value: object, active: set[int], omit: Collection[str] = ()) -> object:
    '''Describe a configuration value for hashing, including dataclass fields hidden from repr.

       Fields of the value itself listed in `omit` are left out.'''
    if value is None or isinstance(value, (str, int, float)):
        return value
    identity = id(value)
    if identity in active:
        return ('repr', repr(value))
    active.add(identity)
    try:
        if is_dataclass(value) and not isinstance(value, type):
            config_type = type(value)
            values = {
                field.name: _config_value(getattr(value, field.name), active) for field in fields(value) if field.name not in omit
            }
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


def _digest(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def _is_fixed(value: object) -> bool:
    '''Return whether a plugin configuration, or a value in one, cannot be modified.

       This is checked for everything _config_value() describes, as the
       hash of a value may leave out parts of it, or be based on its
       identity. Other values are trusted if their type defines a hash.'''
    if value is None or isinstance(value, (str, bytes, int, float)):
        return True
    if is_dataclass(value) and not isinstance(value, type):
        frozen = cast('Any', value).__dataclass_params__.frozen
        return frozen and all(_is_fixed(getattr(value, field.name)) for field in fields(value))
    if type(value).__hash__ is object.__hash__:
        return False
    try:
        hash(value)
    except TypeError:
        return False
    if isinstance(value, Mapping):
        return all(_is_fixed(key) and _is_fixed(item) for key, item in value.items())
    return not isinstance(value, (Sequence, Set)) or all(map(_is_fixed, value))


def _counters(manager: PluginManager) -> _Counters:
    '''Return values that differ whenever anything the environment is worked out from has changed, other than modified configuration.'''
    return (
        manager.generation, FORMAT_REGISTRY.generation, CONTAINER_REGISTRY.generation, PATCH_REGISTRY.generation,
        NAME_REGISTRY.generation, get_max_expanded_size(),
    )


def _init_registries() -> None:
    '''Load every plugin that can be part of the environment.'''
    for registry in (FORMAT_REGISTRY, CONTAINER_REGISTRY, PATCH_REGISTRY, NAME_REGISTRY):
        registry.init()


def _snapshot(manager: PluginManager) -> tuple[Environment, _Configs | None]:
    '''Work out the environment for a plugin manager.

       The plugins are returned with their configuration as well, or None
       if any of them has configuration that may change unnoticed, in which
       case the environment MUST NOT be kept.'''
    registries = (FORMAT_REGISTRY, CONTAINER_REGISTRY, PATCH_REGISTRY, NAME_REGISTRY)
    # Filename parsers only change reports, whose keys include `name_parsers`.
    formats = tuple(registry.detection_signature() for registry in (FORMAT_REGISTRY, CONTAINER_REGISTRY, PATCH_REGISTRY))
    modules = {module.module: module.version for module in manager.modules()}
    versions = {}
    plugins = {}
    values = {}
    configs: list[tuple[FritPlugin[Any], object]] = []
    fixed = True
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
        # Preferred extensions only affect the names of files that are written, and conversion options only their contents.
        # The priorities of active formats are already part of `formats`, and those of filename parsers of `name_parsers`.
        omit = ('priorities', 'preferred_extensions', 'conversion') if isinstance(plugin, FormatPlugin) else ()
        described = is_dataclass(config) and not isinstance(config, type)
        values[ident] = _config_value(config, set(), omit) if described else repr(config)
        configs.append((plugin, config))
        fixed = fixed and not info.config_replaced and _is_fixed(config)
        plugins[ident] = (plugin, registrations)
        for ref in info.requires:
            dependency = str(ref)
            dependencies.add(dependency)
            pending.append(dependency)
    common = (values, get_max_expanded_size(), _REPORT_COMPATIBILITY)
    environment = Environment(
        selection_signature=_digest(('selection', formats, *common)), content_signature=_digest(('content', *common)),
        versions=frozendict(versions), plugins=frozendict(plugins),
        name_parsers=tuple(name for name, *_ in NAME_REGISTRY.detection_signature()),
    )
    return environment, tuple(configs) if fixed else None


def current_environment() -> Environment:
    '''Return the environment for the active plugin manager, loading the plugins that can be part of it.

       The same object is returned until the active plugin manager, the
       state or configuration of its plugins, the registered formats, or
       the expanded size limit changes. If a plugin that is part of the
       environment has configuration that can be modified, including any
       value nested in it, or has replaced its configuration, the
       environment is worked out again for each call.'''
    manager = active_plugin_manager()
    with _KEPT_LOCK:
        kept = _KEPT.get(manager)
    if kept is not None and kept.counters == _counters(manager) and all(plugin.config is config for plugin, config in kept.configs):
        return kept.environment

    # Loading the plugins changes the counters, so it is done before reading them.
    _init_registries()
    while True:
        counters = _counters(manager)
        environment, configs = _snapshot(manager)
        if _counters(manager) == counters:
            break

    with _KEPT_LOCK:
        if configs is not None:
            _KEPT[manager] = _Kept(environment=environment, counters=counters, configs=configs)
        elif kept is not None and _KEPT.get(manager) is kept:
            # The old environment would keep unloaded plugins alive. One stored by another thread in the meantime is left alone.
            del _KEPT[manager]
    return environment


def _clear() -> None:
    '''Forget the environments kept by current_environment() and the answers of check_environment(), for tests that replace
       parts of this module.'''
    global _ACTIONS

    with _ACTIONS_LOCK:
        _ACTIONS = None
    with _KEPT_LOCK:
        _KEPT.clear()


def _version_action(entry: RecordEnvironment, environment: Environment, format_id: str) -> ROMInfoCacheAction:
    '''Decide what remains valid of an entry whose signature is current, from the plugin versions it was made with.'''
    versions = environment.versions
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
        plugin, formats = environment.plugins[ident]
        relevant = (format_id,) if format_id in formats else formats
        for name in relevant or (format_id,):
            action = plugin.rom_info_cache_action(name, previous, version)
            if action is ROMInfoCacheAction.REFRESH_ALL:
                return action
            if action is ROMInfoCacheAction.REFRESH_METADATA:
                result = action
    return result


type _Actions = dict[tuple[RecordEnvironment, bool, str], ROMInfoCacheAction]

# The answers of check_environment() for the environment they apply to, which is replaced as a whole when that changes.
_ACTIONS: tuple[Environment, _Actions] | None = None
_ACTIONS_LOCK: Final = Lock()
# How many answers are kept. There are only a few environments in practice.
_MAX_ACTIONS: Final = 0x4000


def record_environment(environment: Environment) -> RecordEnvironment:
    '''Return what is stored in the ROM cache about an environment.'''
    return RecordEnvironment(
        selection_signature=environment.selection_signature, content_signature=environment.content_signature,
        plugins=environment.versions, version=VERSION,
    )


def check_environment(entry: RecordEnvironment, kind: RecordKind, format_id: str) -> ROMInfoCacheAction:
    '''Decide what remains valid of an entry of the ROM cache in the current environment, as frit.core.rom.cache.EnvironmentCheck does.

       Priorities of formats only matter for selections, and for playlists,
       as the format of their first entry is detected when it is needed.'''
    global _ACTIONS

    environment = current_environment()
    selecting = kind == 'selection' or is_playlist(format_id)
    if selecting:
        current = entry.selection_signature == environment.selection_signature
    else:
        current = entry.content_signature == environment.content_signature
    if not current:
        return ROMInfoCacheAction.REFRESH_ALL
    if entry.version == VERSION and entry.plugins == environment.versions:
        return ROMInfoCacheAction.KEEP

    key = (entry, selecting, format_id)
    with _ACTIONS_LOCK:
        action = _ACTIONS[1].get(key) if _ACTIONS is not None and _ACTIONS[0] is environment else None
    if action is None:
        # This calls plugins, so it is done without the lock. Threads that get here at the same time find the same answer.
        action = _version_action(entry, environment, format_id)
        with _ACTIONS_LOCK:
            if _ACTIONS is None or _ACTIONS[0] is not environment or len(_ACTIONS[1]) >= _MAX_ACTIONS:
                _ACTIONS = (environment, {})
            _ACTIONS[1][key] = action
    return action


__all__: Final = ('Environment', 'check_environment', 'current_environment', 'record_environment')
